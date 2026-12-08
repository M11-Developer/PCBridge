import sys,json,urllib.request,urllib.error,base64
from pathlib import Path
root=Path(__file__).resolve().parent
if len(sys.argv)<2 or sys.argv[1] not in ('list','screenshot','inspect','click','details','scroll','write_code','solver','retry','scripts','evidence','evaluate','cdp','navigate','reload','create_tab','close_tab'): raise SystemExit('Usage: client.py list | screenshot TAB_ID | inspect TAB_ID')
body={'op':sys.argv[1]}
if body['op'] not in ('list','create_tab'): body['tabId']=int(sys.argv[2])
if body['op']=='create_tab': body['url']=sys.argv[2]
if body['op'] in ('click','scroll'): body['x']=float(sys.argv[3]); body['y']=float(sys.argv[4])
if body['op']=='scroll': body['dy']=float(sys.argv[5])
if body['op'] in ('evaluate','cdp','navigate','reload','close_tab'):
 if len(sys.argv)<4: raise SystemExit('General command requires TAB_ID and exact ORIGIN')
 body['expectedOrigin']=sys.argv[3]
if body['op']=='evaluate': body['expression']=Path(sys.argv[4]).read_text(encoding='utf8')
if body['op']=='cdp': body['method']=sys.argv[4]; body['params']=json.loads(Path(sys.argv[5]).read_text(encoding='utf8'))
if body['op']=='navigate': body['url']=sys.argv[4]
if body['op']=='evidence': body['index']=int(sys.argv[3])
if body['op']=='retry': body['index']=int(sys.argv[3])
if body['op']=='solver': body['action']=sys.argv[3]
if body['op']=='write_code': body['index']=int(sys.argv[3]); body['code']=Path(sys.argv[4]).read_text(encoding='utf8')
key=(root/'eye-secret.txt').read_text(encoding='utf8').strip()
request=urllib.request.Request('http://127.0.0.1:18787/rpc',data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},method='POST')
try:
 with urllib.request.urlopen(request,timeout=36) as r: result=json.load(r)
except urllib.error.HTTPError as e: result=json.loads(e.read())
if result.get('ok') and body['op']=='screenshot':
 content=result['result'].pop('imageBase64')
 (root/'latest-screenshot.b64').write_text(content,encoding='ascii')
 result['result']['file']='latest-screenshot.b64'
 result['result']['encoded_chars']=len(content)
print(json.dumps(result,ensure_ascii=False))
