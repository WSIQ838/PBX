"""Native TLS/SDES echo peer for the disposable mixed browser CI only."""
from pathlib import Path
import os
import socket

ROOT = Path("/tmp/pbx-mixed-peer")
CERT = Path("/run/pbx-test")
if (os.environ.get("GITHUB_ACTIONS") != "true" or
    os.environ.get("PBX_MIXED_FIXTURE") != "1" or
    socket.gethostbyname("carrier-fixture.test") != "127.0.0.1" or
    socket.gethostbyname("pbx-carrier-fixture.test") != "127.0.0.1"):
    raise SystemExit("Refusing to start outside isolated mixed fixture")
with socket.socket() as check:
    check.bind(("192.0.0.9",0)) # local namespace alias must exist, no external connection
ROOT.mkdir(mode=0o700)
for directory in ("db", "run", "spool", "log", "var", "keys"):
    (ROOT / directory).mkdir(mode=0o700)

def write(name, contents):
    (ROOT / name).write_text(contents, encoding="utf-8")

write("asterisk.conf", f"""[directories]
astetcdir => {ROOT}
astmoddir => /usr/lib/asterisk/modules
astvarlibdir => {ROOT}/var
astdbdir => {ROOT}/db
astkeydir => {ROOT}/keys
astdatadir => /usr/share/asterisk
astagidir => {ROOT}/var
astspooldir => {ROOT}/spool
astrundir => {ROOT}/run
astlogdir => {ROOT}/log
[options]
runuser = asterisk
rungroup = asterisk
defaultlanguage = en
verbose = 2
""")
write("modules.conf", (Path("/etc/asterisk/modules.conf").read_text() +
      "\nnoload => res_pjsip_transport_websocket.so\nnoload => res_http_websocket.so\n"))
write("logger.conf", "[general]\nqueue_log=no\n[logfiles]\nconsole => notice,warning,error,verbose\n")
write("http.conf", "[general]\nenabled=no\n")
write("manager.conf", "[general]\nenabled=no\n")
write("ari.conf", "[general]\nenabled=no\n")
write("cdr.conf", "[general]\nenable=no\n")
write("rtp.conf", "[general]\nrtpstart=11000\nrtpend=11020\nstrictrtp=yes\nicesupport=no\n")
write("pjsip.conf", f"""[global]
type=global
endpoint_identifier_order=ip,username
[fixture-tls]
type=transport
protocol=tls
bind=127.0.0.1:5062
method=tlsv1_2
cert_file={CERT}/peer.crt
priv_key_file={CERT}/peer.key
verify_client=no
[fixture-inbound]
type=transport
protocol=tls
bind=192.0.0.9:5065
method=tlsv1_2
cert_file={CERT}/peer.crt
priv_key_file={CERT}/peer.key
verify_server=yes
ca_list_file=/run/pbx-tls/sip.crt
[pbx]
type=endpoint
transport=fixture-inbound
aors=pbx
context=default
disallow=all
allow=ulaw,alaw
media_encryption=sdes
media_encryption_optimistic=no
media_address=192.0.0.9
bind_rtp_to_media_address=yes
direct_media=no
ice_support=no
allow_transfer=no
from_domain=carrier-fixture.test
[pbx]
type=aor
contact=sips:pbx-carrier-fixture.test:5061
[fixture]
type=endpoint
transport=fixture-tls
context=fixture
disallow=all
allow=ulaw,alaw
media_encryption=sdes
media_encryption_optimistic=no
direct_media=no
rtp_symmetric=yes
force_rport=yes
ice_support=no
identify_by=ip
allow_transfer=no
[fixture-identify]
type=identify
endpoint=fixture
match=127.0.0.1/32
""")
write("extensions.conf", """[default]
exten => s,1,Hangup(21)
[fixture]
exten => +12025550102,1,Answer()
 same => n,Echo()
 same => n,Hangup()
exten => s,1,Hangup(21)
""")
os.execvp("asterisk", ["asterisk", "-f", "-C", str(ROOT/"asterisk.conf")])
