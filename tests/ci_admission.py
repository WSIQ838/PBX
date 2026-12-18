"""Disposable Docker-only synthetic Local channel admission fixture; never run on a live PBX."""
import subprocess,time,datetime,re,os
project=os.environ.get("COMPOSE_PROJECT_NAME","")
if os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("PBX_DISPOSABLE_ADMISSION")!="1" or not re.fullmatch(r"pbx-ci-admission-[0-9]+-[0-9]+",project):
    raise SystemExit("Refusing to run outside the dedicated GitHub Actions admission lab")
def cli(cmd):
    return subprocess.check_output(["docker","compose","--project-name",project,"exec","-T","asterisk","asterisk","-rx",cmd],text=True)
for module in ("func_lock.so","func_groupcount.so","func_db.so","func_strings.so"):
    assert "Running" in cli("module show like "+module),module
assert "No objects found" in cli("pjsip show endpoints"),"Lab engine must have no SIP endpoints"
assert "TRYLOCK" in cli("dialplan show pbx-paid-admission")
# Inject a test-only dialplan context into the disposable engine. It has no
# SIP trunks, no Dial application, and is not reachable from phone contexts.
for priority,app in enumerate(("Answer()","Gosub(pbx-paid-admission,s,1(101,300))",
    "Set(DB(pbx-ci-admit/result)=${GOSUB_RETVAL})","Wait(8)","Hangup()"),1):
    output=cli(f"dialplan add extension 1,{priority},{app} into pbx-ci-admit")
    assert "failed" not in output.lower(),output
assert "Gosub" in cli("dialplan show pbx-ci-admit")
cli("database del pbx-paid-admission 101")
cli("database del pbx-paid-budget global")
def attempt(expected):
    cli("database del pbx-ci-admit result")
    cli("channel originate Local/1@pbx-ci-admit/n application Wait 10")
    for _ in range(20):
        output=cli("database get pbx-ci-admit result")
        if "Value:" in output:
            assert ("Value: "+expected) in output,output
            return
        time.sleep(.5)
    raise RuntimeError("Local admission test did not return a result")
attempt("OK")
record=cli("database get pbx-paid-admission 101")
assert re.search(r"Value: \d{8}:1:\d+",record),record
budget=cli("database get pbx-paid-budget global")
assert re.search(r"Value: \d{8}:300",budget),budget
attempt("DENIED") # concurrent same extension / minimum spacing
assert cli("database get pbx-paid-admission 101")==record
assert cli("database get pbx-paid-budget global")==budget
time.sleep(11)
day=datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
cli(f"database put pbx-paid-admission 101 {day}:10:{int(time.time())-60}")
attempt("DENIED") # daily count, even after spacing
cli("database put pbx-paid-admission 101 corrupt")
attempt("DENIED") # malformed counter must fail closed
cli("database del pbx-paid-admission 101")
cli(f"database put pbx-paid-budget global {day}:600")
attempt("DENIED")
assert "not found" in cli("database get pbx-paid-admission 101").lower()
cli("database put pbx-paid-budget global corrupt")
attempt("DENIED")
cli("database del pbx-paid-budget global")
cli("database del pbx-ci-admit result")
time.sleep(11)

# Test trunk capacity on disposable Local channels only. No SIP endpoints or
# provider routes exist. Two different trunk groups are independently capped.
def trunk_context(extension,group):
    for priority,app in enumerate(("Answer()",f"Gosub(pbx-trunk-admission,s,1({group},1))",
        f"Set(DB(pbx-ci-trunk/{extension})=${{GOSUB_RETVAL}})","Wait(8)","Hangup()"),1):
        assert "failed" not in cli(f"dialplan add extension {extension},{priority},{app} into pbx-ci-trunk").lower()
def trunk_attempt(extension,expected):
    cli(f"database del pbx-ci-trunk {extension}")
    cli(f"channel originate Local/{extension}@pbx-ci-trunk/n application Wait 10")
    for _ in range(20):
        result=cli(f"database get pbx-ci-trunk {extension}")
        if "Value:" in result:
            assert ("Value: "+expected) in result,result
            return
        time.sleep(.5)
    raise RuntimeError("No synthetic trunk admission receipt")
trunk_context("1","fixture-primary");trunk_context("2","fixture-backup")
trunk_attempt("1","OK")
trunk_attempt("1","DENIED")
trunk_attempt("2","OK")
time.sleep(11)
trunk_attempt("1","OK")
time.sleep(11)
cli("database deltree pbx-ci-trunk")
print("Per-trunk channel capacity verified with two independent synthetic groups")
