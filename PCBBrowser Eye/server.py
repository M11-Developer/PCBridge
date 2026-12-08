import json, queue, threading, secrets, hmac, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT=Path(__file__).resolve().parent
TOKEN=(ROOT/'eye-secret.txt').read_text(encoding='utf8').strip()
q=queue.Queue(maxsize=5); pending={}; lock=threading.Lock()
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*a): pass
 def respond(self,status,obj):
  b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(status)
  origin=self.headers.get('Origin','')
  if origin.startswith('chrome-extension://'):
   self.send_header('Access-Control-Allow-Origin',origin); self.send_header('Vary','Origin')
  self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(b)
 def do_OPTIONS(self):
  origin=self.headers.get('Origin','')
  if not origin.startswith('chrome-extension://'): return self.respond(403,{'ok':False})
  self.send_response(204); self.send_header('Access-Control-Allow-Origin',origin); self.send_header('Access-Control-Allow-Methods','POST'); self.send_header('Access-Control-Allow-Headers','Authorization, Content-Type');self.end_headers()
 def do_POST(self):
  if self.client_address[0]!='127.0.0.1': return self.respond(403,{'ok':False})
  origin=self.headers.get('Origin','')
  if origin and not origin.startswith('chrome-extension://'): return self.respond(403,{'ok':False})
  if not hmac.compare_digest(self.headers.get('Authorization',''), 'Bearer '+TOKEN): return self.respond(401,{'ok':False})
  try:
   size=int(self.headers.get('Content-Length','0'))
   if size < 0 or size > 9000000: return self.respond(413,{'ok':False})
   body=json.loads(self.rfile.read(size) or b'{}')
   if not isinstance(body,dict): return self.respond(400,{'ok':False})
  except Exception: return self.respond(400,{'ok':False})
  if self.path=='/poll':
   try:
    task=q.get(timeout=18)
    with lock:
     if task['id'] not in pending: task=None
   except queue.Empty: task=None
   return self.respond(200,{'task':task})
  if self.path=='/result':
   with lock: p=pending.get(body.get('id'))
   if p: p['result']=body;p['event'].set()
   return self.respond(200,{'ok':bool(p)})
  if self.path=='/rpc':
   op=body.get('op'); tid=body.get('tabId')
   if op not in ('list','screenshot','inspect','click','details','scroll','write_code','solver','retry','scripts','evidence','evaluate','cdp','navigate','reload','create_tab','close_tab'): return self.respond(400,{'ok':False,'error':'unsupported operation'})
   if op not in ('list','create_tab') and (not isinstance(tid,int) or isinstance(tid,bool)): return self.respond(400,{'ok':False,'error':'tabId required'})
   reqid=secrets.token_urlsafe(12); event=threading.Event(); task={'id':reqid,'op':op,'tabId':tid, 'x':body.get('x'), 'y':body.get('y'), 'dy':body.get('dy'), 'index':body.get('index'), 'code':body.get('code'), 'action':body.get('action'), 'expectedOrigin':body.get('expectedOrigin'), 'expression':body.get('expression'), 'method':body.get('method'), 'params':body.get('params'), 'url':body.get('url')}
   with lock: pending[reqid]={'event':event}
   try:
    try: q.put_nowait(task)
    except queue.Full: return self.respond(503,{'ok':False,'error':'Queue full'})
    if not event.wait(30): return self.respond(504,{'ok':False,'error':'Extension unavailable or disabled'})
    with lock: result=pending[reqid]['result']
    result.pop('id',None); return self.respond(200,result)
   finally:
    with lock: pending.pop(reqid,None)
  return self.respond(404,{'ok':False})
if __name__=='__main__':
 server=ThreadingHTTPServer(('127.0.0.1',18787),Handler);server.daemon_threads=True
 print('PCBBrowser Eye server listening on 127.0.0.1:18787',flush=True);server.serve_forever()
