"""Small self-hosted assistant chat. Owner and worker credentials are separate."""
import base64,hashlib,hmac,json,os,secrets,sqlite3,time,urllib.parse
from pathlib import Path
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from contextlib import contextmanager

ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get("CHAT_DATA","./data")).resolve()
OWNER=os.environ.get("CHAT_OWNER_TOKEN","")
WORKER=os.environ.get("CHAT_WORKER_TOKEN","")
if len(OWNER)<24 or len(WORKER)<24 or OWNER==WORKER:raise SystemExit("Set two different CHAT_OWNER_TOKEN and CHAT_WORKER_TOKEN secrets (24+ chars).")
DATA.mkdir(parents=True,exist_ok=True,mode=0o700)
SESSION=hmac.new(OWNER.encode(),b"dot-weichat-session-v1",hashlib.sha256).hexdigest()
MAX_FILE=8*1024*1024;MAX_BODY=12*1024*1024
def ident():return secrets.token_hex(16)
def stamp():return time.time()
def require(x):
 if not x:raise ValueError("Invalid request")
def valid_str(v,limit=2000,empty=False):
 if not isinstance(v,str) or len(v)>limit or (not empty and not v.strip()):raise ValueError("Invalid text")
 return v.strip()
@contextmanager
def db():
 c=sqlite3.connect(DATA/"chat.sqlite3",timeout=10);c.row_factory=sqlite3.Row;c.execute("PRAGMA foreign_keys=ON");c.execute("PRAGMA journal_mode=WAL")
 try:yield c;c.commit()
 except: c.rollback();raise
 finally:c.close()
def init():
 with db() as c:c.executescript("""
 CREATE TABLE IF NOT EXISTS roles(id TEXT PRIMARY KEY,name TEXT NOT NULL,intro TEXT NOT NULL,memory TEXT NOT NULL DEFAULT '');
 CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY,name TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('direct','group')));
 CREATE TABLE IF NOT EXISTS members(chat TEXT REFERENCES chats(id),role TEXT REFERENCES roles(id),PRIMARY KEY(chat,role));
 CREATE TABLE IF NOT EXISTS messages(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE NOT NULL,chat TEXT REFERENCES chats(id),sender TEXT NOT NULL,text TEXT NOT NULL,at REAL NOT NULL,client TEXT,UNIQUE(chat,sender,client));
 CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,mid TEXT REFERENCES messages(id),name TEXT,mime TEXT,body BLOB,sha TEXT);
 CREATE TABLE IF NOT EXISTS memories(chat TEXT REFERENCES chats(id),role TEXT REFERENCES roles(id),summary TEXT NOT NULL,PRIMARY KEY(chat,role));
 CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,mid TEXT REFERENCES messages(id),role TEXT REFERENCES roles(id),state TEXT CHECK(state IN ('queued','leased','replied')),lease TEXT,until REAL,worker TEXT,reply TEXT,UNIQUE(mid,role));
 """)
def rows(c,q,args=()):return [dict(r) for r in c.execute(q,args)]
def messages(c,chat,upto=9223372036854775807):
 out=rows(c,"SELECT * FROM (SELECT seq,id,chat,sender,text,at FROM messages WHERE chat=? AND seq<=? ORDER BY seq DESC LIMIT 100) ORDER BY seq",(chat,upto))
 for m in out:m["attachments"]=rows(c,"SELECT id,name,mime,length(body) size,sha FROM files WHERE mid=?",(m["id"],))
 return out
def context_messages(c,chat,upto):
 # Owner messages are bounded by the claimed turn, but a completed reply to
 # an earlier owner turn may have been written after this owner's message.
 # Order by causal turn, not arrival sequence; exclude all later owner turns.
 out=rows(c,'''SELECT * FROM (
 SELECT m.seq,m.id,m.chat,m.sender,m.text,m.at,
 CASE WHEN m.sender='owner' THEN m.seq ELSE prior.seq END turn_seq
 FROM messages m LEFT JOIN jobs j ON j.reply=m.id
 LEFT JOIN messages prior ON prior.id=j.mid
 WHERE m.chat=? AND ((m.sender='owner' AND m.seq<=?)
 OR (j.state='replied' AND prior.chat=m.chat AND prior.seq<?))
 ORDER BY turn_seq DESC,m.seq DESC LIMIT 100
 ) ORDER BY turn_seq,seq''',(chat,upto,upto))
 for m in out:
  m.pop("turn_seq")
  m["attachments"]=rows(c,"SELECT id,name,mime,length(body) size,sha FROM files WHERE mid=?",(m["id"],))
 return out
def mime(raw):
 if raw.startswith(b"\x89PNG\r\n\x1a\n"):return "image/png"
 if raw.startswith(b"\xff\xd8\xff"):return "image/jpeg"
 if raw[:4]==b"RIFF" and raw[8:12]==b"WEBP":return "image/webp"
 return "application/octet-stream"
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*_):pass
 def reply(self,status,payload,m="application/json; charset=utf-8",heads=None):
  b=payload if isinstance(payload,bytes) else json.dumps(payload,ensure_ascii=False).encode()
  self.send_response(status);self.send_header("Content-Type",m);self.send_header("Content-Length",str(len(b)));self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.send_header("Referrer-Policy","no-referrer");self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
  for k,v in (heads or {}).items():self.send_header(k,v)
  self.end_headers();self.wfile.write(b)
 def owner(self):
  return any(hmac.compare_digest(x.strip(),"chat_session="+SESSION) for x in self.headers.get("Cookie","").split(";"))
 def worker(self):return hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+WORKER)
 def body(self):
  if len(self.headers.get_all("Content-Length",[]))!=1 or self.headers.get("Transfer-Encoding"):raise ValueError("Invalid request length")
  n=int(self.headers.get("Content-Length","0"))
  if n<0 or n>MAX_BODY:raise ValueError("Request too large")
  return json.loads(self.rfile.read(n))
 def same_origin(self):
  origin=self.headers.get("Origin")
  if not origin:return True
  a=urllib.parse.urlsplit(origin)
  return a.scheme in ("https","http") and a.netloc==self.headers.get("Host")
 def do_GET(self):
  try:
   q=urllib.parse.urlsplit(self.path);p=q.path;v=urllib.parse.parse_qs(q.query)
   if p in ("/","/app.js","/style.css","/manifest.webmanifest","/icon.svg"):
    f={"/":"index.html","/app.js":"app.js","/style.css":"style.css","/manifest.webmanifest":"manifest.webmanifest","/icon.svg":"icon.svg"}[p];m={"html":"text/html; charset=utf-8","js":"text/javascript; charset=utf-8","css":"text/css; charset=utf-8","webmanifest":"application/manifest+json","svg":"image/svg+xml"}[f.rsplit(".",1)[-1]]
    return self.reply(200,(ROOT/"web"/f).read_bytes(),m)
   if p=="/api/worker/file":
    if not self.worker():return self.reply(401,{"error":"Worker authentication required"})
    with db() as c:
     row=c.execute("SELECT f.* FROM files f JOIN jobs j ON f.mid=j.mid WHERE j.id=? AND j.lease=? AND j.state='leased' AND j.until>? AND f.id=?",(v.get("job",[""])[0],v.get("lease",[""])[0],stamp(),v.get("id",[""])[0])).fetchone()
     return self.file(row)
   if not self.owner():return self.reply(401,{"error":"Owner login required"})
   with db() as c:
    if p=="/api/state":
     return self.reply(200,{"roles":rows(c,"SELECT id,name,intro FROM roles ORDER BY name"),"chats":rows(c,"SELECT c.*, (SELECT text FROM messages m WHERE m.chat=c.id ORDER BY seq DESC LIMIT 1) last, (SELECT max(at) FROM messages m WHERE m.chat=c.id) at FROM chats c ORDER BY at DESC,name")})
    if p=="/api/thread":
     chat=v.get("chat",[""])[0];require(c.execute("SELECT 1 FROM chats WHERE id=?",(chat,)).fetchone())
     return self.reply(200,{"messages":messages(c,chat)})
    if p=="/api/file":
     return self.file(c.execute("SELECT * FROM files WHERE id=?",(v.get("id",[""])[0],)).fetchone())
   return self.reply(404,{"error":"Not found"})
  except (ValueError,AssertionError,KeyError,sqlite3.Error):return self.reply(400,{"error":"Invalid request"})
 def file(self,row):
  if not row:return self.reply(404,{"error":"Not found"})
  name=urllib.parse.quote(row["name"],safe="")
  return self.reply(200,row["body"],row["mime"],{"Content-Disposition":"attachment; filename*=UTF-8''"+name,"Content-Security-Policy":"sandbox; default-src 'none'"})
 def do_POST(self):
  try:
   p=urllib.parse.urlsplit(self.path).path
   if not self.same_origin():return self.reply(403,{"error":"Cross-origin requests refused"})
   d=self.body()
   if p=="/api/login":
    if not isinstance(d.get("token"),str) or not hmac.compare_digest(d["token"],OWNER):return self.reply(401,{"error":"Invalid login"})
    secure="; Secure" if os.environ.get("CHAT_SECURE_COOKIE","1")=="1" else ""
    return self.reply(200,{"ok":True},heads={"Set-Cookie":"chat_session="+SESSION+"; Path=/; HttpOnly; SameSite=Strict"+secure})
   if p.startswith("/api/worker/"):
    if not self.worker():return self.reply(401,{"error":"Worker authentication required"})
    return self.worker_post(p,d)
   if not self.owner():return self.reply(401,{"error":"Owner login required"})
   with db() as c:
    c.execute("BEGIN IMMEDIATE")
    if p=="/api/role":
     name=valid_str(d["name"],80);intro=valid_str(d.get("intro",""),2000,True);rid=ident()
     c.execute("INSERT INTO roles(id,name,intro) VALUES(?,?,?)",(rid,name,intro));c.execute("INSERT INTO chats VALUES(?,?,?)",(rid,name,"direct"));c.execute("INSERT INTO members VALUES(?,?)",(rid,rid))
     c.commit();return self.reply(200,{"id":rid})
    if p=="/api/group":
     name=valid_str(d["name"],80);members=list(set(d["members"]));require(1<=len(members)<=64);cid=ident();c.execute("INSERT INTO chats VALUES(?,?,?)",(cid,name,"group"))
     for r in members:c.execute("INSERT INTO members VALUES(?,?)",(cid,r))
     c.commit();return self.reply(200,{"id":cid})
    if p=="/api/send":
     chat=valid_str(d["chat"],60);text=valid_str(d.get("text",""),16000,True);client=valid_str(d["client"],100);files=d.get("files",[]);require(isinstance(files,list) and len(files)<=4 and (text or files))
     existing=c.execute("SELECT id FROM messages WHERE chat=? AND sender='owner' AND client=?",(chat,client)).fetchone()
     if existing:return self.reply(200,{"id":existing[0]})
     uid=ident();c.execute("INSERT INTO messages(id,chat,sender,text,at,client) VALUES(?,?,?,?,?,?)",(uid,chat,"owner",text,stamp(),client))
     total=0
     for f in files:
      name=valid_str(f["name"],180);require("/" not in name and chr(92) not in name and chr(0) not in name)
      raw=base64.b64decode(f["data"],validate=True);total+=len(raw);require(0<len(raw)<=MAX_FILE and total<=MAX_FILE)
      c.execute("INSERT INTO files VALUES(?,?,?,?,?,?)",(ident(),uid,name,mime(raw),raw,hashlib.sha256(raw).hexdigest()))
     for role, in c.execute("SELECT role FROM members WHERE chat=?",(chat,)).fetchall():c.execute("INSERT INTO jobs(id,mid,role,state) VALUES(?,?,?,'queued')",(ident(),uid,role))
     c.commit();return self.reply(200,{"id":uid})
   return self.reply(404,{"error":"Not found"})
  except (KeyError,ValueError,AssertionError,TypeError,sqlite3.Error):return self.reply(400,{"error":"Invalid request"})
 def worker_post(self,p,d):
  if p=="/api/worker/claim":
   worker=valid_str(d["worker"],100);deadline=stamp()+min(30,max(0,int(d.get("wait",20))))
   while True:
    with db() as c:
     c.execute("BEGIN IMMEDIATE");j=c.execute("SELECT j.*,m.chat,m.text FROM jobs j JOIN messages m ON m.id=j.mid WHERE (j.state='queued' OR (j.state='leased' AND j.until<?)) AND NOT EXISTS (SELECT 1 FROM jobs z JOIN messages mz ON mz.id=z.mid WHERE z.role=j.role AND mz.chat=m.chat AND z.id<>j.id AND z.state='leased' AND z.until>?) ORDER BY m.seq LIMIT 1",(stamp(),stamp())).fetchone()
     if j:
      lease=ident();c.execute("UPDATE jobs SET state='leased',lease=?,until=?,worker=? WHERE id=?",(lease,stamp()+120,worker,j["id"]));role=dict(c.execute("SELECT id,name,intro FROM roles WHERE id=?",(j["role"],)).fetchone());mem=c.execute("SELECT summary FROM memories WHERE chat=? AND role=?",(j["chat"],j["role"])).fetchone();role["memory"]=mem[0] if mem else "";history=context_messages(c,j["chat"],c.execute("SELECT seq FROM messages WHERE id=?",(j["mid"],)).fetchone()[0])
      result={"id":j["id"],"lease":lease,"role":role,"chat":j["chat"],"message":j["text"],"history":history}
      c.commit();return self.reply(200,result)
    if stamp()>=deadline:return self.reply(200,None)
    time.sleep(.25)
  if p=="/api/worker/reply":
   text=valid_str(d["text"],16000);job=valid_str(d["id"],60);lease=valid_str(d["lease"],60)
   with db() as c:
    c.execute("BEGIN IMMEDIATE");j=c.execute("SELECT j.*,m.chat FROM jobs j JOIN messages m ON m.id=j.mid WHERE j.id=?",(job,)).fetchone();require(j and hmac.compare_digest(j["lease"] or "",lease))
    if j["state"]=="replied":return self.reply(200,{"id":j["reply"]})
    require(j["state"]=="leased" and j["until"]>stamp());rid=ident();c.execute("INSERT INTO messages(id,chat,sender,text,at) VALUES(?,?,?,?,?)",(rid,j["chat"],j["role"],text,stamp()));c.execute("UPDATE jobs SET state='replied',reply=? WHERE id=?",(rid,job))
    if "memory" in d:c.execute("INSERT INTO memories VALUES(?,?,?) ON CONFLICT(chat,role) DO UPDATE SET summary=excluded.summary",(j["chat"],j["role"],valid_str(d["memory"],8000,True)))
    c.commit();return self.reply(200,{"id":rid})
  return self.reply(404,{"error":"Not found"})
if __name__=="__main__":
 init();ThreadingHTTPServer((os.environ.get("CHAT_BIND","127.0.0.1"),int(os.environ.get("CHAT_PORT","8080"))),Handler).serve_forever()

