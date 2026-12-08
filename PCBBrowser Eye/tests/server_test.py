import tempfile,shutil,importlib.util,threading,urllib.request,urllib.error,json
from pathlib import Path
from http.server import ThreadingHTTPServer
with tempfile.TemporaryDirectory() as temp:
 p=Path(temp);shutil.copy(Path(__file__).resolve().parents[1]/'server.py',p/'server.py');(p/'eye-secret.txt').write_text('temporary-test-key');sp=importlib.util.spec_from_file_location('eye_server',p/'server.py');m=importlib.util.module_from_spec(sp);sp.loader.exec_module(m)
 server=ThreadingHTTPServer(('127.0.0.1',0),m.Handler);server.daemon_threads=True;threading.Thread(target=server.serve_forever,daemon=True).start();port=server.server_address[1]
 def post(path,obj,auth='temporary-test-key',origin=None):
  headers={'Content-Type':'application/json'}
  if auth is not None:headers['Authorization']='Bearer '+auth
  if origin:headers['Origin']=origin
  req=urllib.request.Request(f'http://127.0.0.1:{port}{path}',data=json.dumps(obj).encode(),headers=headers)
  try:
   with urllib.request.urlopen(req,timeout=5) as r:return r.status,json.load(r)
  except urllib.error.HTTPError as e:return e.code,json.load(e)
 assert post('/rpc',{'op':'list'},auth='wrong')[0]==401
 assert post('/rpc',{'op':'list'},origin='https://example.com')[0]==403
 assert post('/rpc',[])[0]==400
 assert post('/rpc',{'op':'evaluate','tabId':'7'})[0]==400
 def worker():
  status,task=post('/poll',{},origin='chrome-extension://test');assert status==200
  t=task['task'];assert t['op']=='evaluate' and t['expectedOrigin']=='https://example.com' and t['expression']=='2+3'
  assert post('/result',{'id':t['id'],'ok':True,'result':{'value':5}},origin='chrome-extension://test')[0]==200
 w=threading.Thread(target=worker);w.start();status,result=post('/rpc',{'op':'evaluate','tabId':7,'expectedOrigin':'https://example.com','expression':'2+3'});w.join();assert status==200 and result['result']['value']==5
 server.shutdown();print('PASS local service: bearer auth, browser Origin rejection, malformed body, generalized task forwarding')
