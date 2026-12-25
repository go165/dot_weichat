"""Optional OpenAI-compatible external model adapter, configured by the operator."""
import os,json,urllib.request,time
BASE=os.environ.get("CHAT_URL","http://127.0.0.1:8080")
TOKEN=os.environ["CHAT_WORKER_TOKEN"]
MODEL_URL=os.environ["MODEL_API_URL"]
MODEL_KEY=os.environ["MODEL_API_KEY"]
MODEL=os.environ["MODEL_NAME"]
def post(url,d,token):
 req=urllib.request.Request(url,json.dumps(d).encode(),{"Authorization":"Bearer "+token,"Content-Type":"application/json"})
 with urllib.request.urlopen(req,timeout=90) as r:return json.load(r)
while True:
 try:
  job=post(BASE+"/api/worker/claim",{"worker":"external-model","wait":25},TOKEN)
  if not job:continue
  role=job["role"];context=[{"role":"system","content":"Identity: "+role["name"]+"\n"+role["intro"]+"\nContext: "+role["memory"]}]
  for m in job["history"]:
   content=m["text"]
   if m["attachments"]:content+="\nAttachments are present; this text-only adapter does not inspect their contents."
   context.append({"role":"assistant" if m["sender"]==role["id"] else "user","content":content})
  answer=post(MODEL_URL,{"model":MODEL,"messages":context},MODEL_KEY)["choices"][0]["message"]["content"]
  post(BASE+"/api/worker/reply",{"id":job["id"],"lease":job["lease"],"text":answer},TOKEN)
 except Exception as exc:
  # No fake response or credentials in logs. Lease expires and can be retried.
  print(type(exc).__name__,flush=True);time.sleep(3)

