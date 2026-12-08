from pathlib import Path
import secrets, json
root=Path(__file__).resolve().parent
key=root/'eye-secret.txt'
if not key.exists(): key.write_text(secrets.token_urlsafe(32),encoding='utf-8')
token=key.read_text(encoding='utf-8').strip()
if not token: raise SystemExit('Empty token; delete eye-secret.txt then retry')
(root/'extension'/'config.js').write_text('const PCB_EYE_TOKEN = '+json.dumps(token)+';\n',encoding='utf-8')
print('PCBBrowser Eye prepared. The local key stays on this device. Do not share it.')
