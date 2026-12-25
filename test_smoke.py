import subprocess,sys,tempfile,os,time,urllib.request,urllib.error,json,socket,secrets,base64
from pathlib import Path
def port():
 s=socket.socket();s.bind(("127.0.0.1",0));p=s.getsockname()[1];s.close();return p
with tempfile.TemporaryDirectory() as tmp:
 p=port();base=f"http://127.0.0.1:{p}";owner=secrets.token_urlsafe(32);worker=secrets.token_urlsafe(32)
 env={**os.environ,"CHAT_OWNER_TOKEN":owner,"CHAT_WORKER_TOKEN":worker,"CHAT_DATA":tmp,"CHAT_PORT":str(p),"CHAT_SECURE_COOKIE":"0"}
 server=subprocess.Popen([sys.executable,str(Path(__file__).with_name("server.py"))],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
 cookie=""
 try:
  def req(path,d=None,kind="owner"):
   headers={"Content-Type":"application/json"}
   if kind=="owner" and cookie:headers["Cookie"]=cookie
   if kind=="worker":headers["Authorization"]="Bearer "+worker
   r=urllib.request.urlopen(urllib.request.Request(base+path,None if d is None else json.dumps(d).encode(),headers),timeout=8)
   return r
  for _ in range(50):
   try:req("/",kind="none").close();break
   except OSError:time.sleep(.1)
  try:req("/api/state",kind="none");raise AssertionError("unauthorized access")
  except urllib.error.HTTPError as e:assert e.code==401
  with req("/api/login",{"token":owner},kind="none") as r:cookie=r.headers["Set-Cookie"].split(";")[0]
  def j(path,d=None,kind="owner"):
   with req(path,d,kind) as r:return json.load(r)
  a=j("/api/role",{"name":"Tutor","intro":"Math exercises"})["id"];b=j("/api/role",{"name":"Engineer","intro":"Software"})["id"]
  one={"chat":a,"text":"Synthetic question","client":"test-1","files":[{"name":"example.txt","data":base64.b64encode(b"synthetic attachment").decode()}]}
  sent=j("/api/send",one);assert j("/api/send",one)==sent
  job=j("/api/worker/claim",{"worker":"synthetic-test","wait":0},"worker");assert job["role"]["id"]==a and "Synthetic question" in job["message"]
  f=job["history"][0]["attachments"][0];assert req("/api/worker/file?job="+job["id"]+"&lease="+job["lease"]+"&id="+f["id"],kind="worker").read()==b"synthetic attachment"
  result={"id":job["id"],"lease":job["lease"],"text":"Synthetic reply"}
  assert j("/api/worker/reply",result,"worker")==j("/api/worker/reply",result,"worker")
  assert len(j("/api/thread?chat="+a)["messages"])==2 and not j("/api/thread?chat="+b)["messages"]
  assert req("/api/file?id="+f["id"]).read()==b"synthetic attachment"
  # Consecutive owner messages can arrive before the first assistant reply.
  # The second lease must retain the completed first reply, but never see the third turn.
  for n in ("FIRST","SECOND","THIRD"):j("/api/send",{"chat":b,"text":n,"client":"causal-"+n})
  first=j("/api/worker/claim",{"worker":"synthetic-test","wait":0},"worker")
  assert [x["text"] for x in first["history"]]==["FIRST"]
  j("/api/worker/reply",{"id":first["id"],"lease":first["lease"],"text":"FIRST_REPLY"},"worker")
  second=j("/api/worker/claim",{"worker":"synthetic-test","wait":0},"worker")
  assert [x["text"] for x in second["history"]]==["FIRST","FIRST_REPLY","SECOND"]
  j("/api/worker/reply",{"id":second["id"],"lease":second["lease"],"text":"SECOND_REPLY"},"worker")
  third=j("/api/worker/claim",{"worker":"synthetic-test","wait":0},"worker")
  assert [x["text"] for x in third["history"]]==["FIRST","FIRST_REPLY","SECOND","SECOND_REPLY","THIRD"]
  j("/api/worker/reply",{"id":third["id"],"lease":third["lease"],"text":"THIRD_REPLY"},"worker")
  group=j("/api/group",{"name":"Example group","members":[a,b]})["id"];j("/api/send",{"chat":group,"text":"Group question","client":"test-group"})
  jobs=[j("/api/worker/claim",{"worker":"synthetic-test","wait":0},"worker") for _ in range(2)]
  assert {x["role"]["id"] for x in jobs}=={a,b}
  server.terminate();server.wait(timeout=8);server=subprocess.Popen([sys.executable,str(Path(__file__).with_name("server.py"))],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
  for _ in range(50):
   try:req("/",kind="none").close();break
   except OSError:time.sleep(.1)
  assert len(j("/api/thread?chat="+a)["messages"])==2 and len(j("/api/state")["roles"])==2
  print("PASS: authorization, identity isolation, idempotency, attachments, group queue, restart durability")
 finally:server.terminate();server.wait(timeout=8)


# Test that authenticated worker/model requests do not send credentials to a redirected origin.
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from agent import post
seen=[]
class Target(BaseHTTPRequestHandler):
 def do_GET(self):seen.append(self.headers.get("Authorization"));self.send_response(200);self.end_headers()
 def do_POST(self):self.do_GET()
 def log_message(self,*_):pass
target=ThreadingHTTPServer(("127.0.0.1",0),Target);Thread(target=target.serve_forever,daemon=True).start()
class Redirect(BaseHTTPRequestHandler):
 def do_POST(self):
  self.send_response(302);self.send_header("Location","http://127.0.0.1:"+str(target.server_port)+"/target");self.end_headers()
 def log_message(self,*_):pass
redir=ThreadingHTTPServer(("127.0.0.1",0),Redirect);Thread(target=redir.serve_forever,daemon=True).start()
try:
 try:post("http://127.0.0.1:"+str(redir.server_port)+"/original",{"test":True},secrets.token_urlsafe(24));raise AssertionError("redirect followed")
 except urllib.error.HTTPError as e:assert e.code==302
 assert not seen
 print("PASS: authenticated redirect blocked; no bearer reached second origin")
finally:redir.shutdown();target.shutdown();redir.server_close();target.server_close()
