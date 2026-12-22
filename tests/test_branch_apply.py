"""Fail-closed gateway recreation and exact running-snapshot verification."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from branch_apply import CONFIG,TLS,DockerGateway,Refused,apply_selected,verify_current,marker
from branch_lifecycle import Lifecycle

def config(target):
    return {"core_ip":"10.77.89.1","vpn_ip":"10.77.90.1","lan_ip":"10.77.91.1","lan_cidr":"10.77.91.0/24",
      "phones":[{"number":"101","desk_password":"a"*48,"core_password":"b"*48,"allowed_targets":[target]}]}

class Engine:
    def __init__(self,folder):
        self.folder=folder;self.id="a"*64;self.image="sha256:"+"b"*64;self.started="initial"
        self.actions=[];self.calls=0;self.upstream=1;self.invalid=False;self.image_moved=False;self.fail=False
    def inspect(self,_):
        return {"id":self.id,"image":self.image,"started":self.started,"mounts":{dest:self.folder/name for dest,name in CONFIG.items()}}
    def runtime(self,info,folder,meta):
        if self.invalid or folder!=self.folder or info["id"]!=self.id:raise Refused("Mismatch")
        return {"upstream_registered":self.upstream,"desk_contacts":0,"active_channels":self.calls,"active_calls":self.calls,
                "expected_phones":meta["phones"]}
    def check_image(self,_):
        if self.image_moved:raise Refused("Image moved")
    def recreate(self,folder):
        self.actions.append(folder)
        if self.fail:raise Refused("Recreation failed")
        self.folder=folder;self.id=("c" if self.id[0]=="a" else "a")*64;self.started=self.id[0]

class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.life=Lifecycle(Path(self.tmp.name)/"life")
        self.first=self.life.stage_document(config("102"))["snapshot"]
        self.second=self.life.stage_document(config("103"))["snapshot"]
        self.life.select(self.first,0,True)
        self.engine=Engine(self.life.current_path())

    def test_explicit_maintenance_and_generation(self):
        self.life.select(self.second,1,True)
        for generation,confirmed in ((2,False),(1,True)):
            with self.assertRaises(Refused if not confirmed else ValueError):
                apply_selected(self.life,self.engine,generation,confirmed)
        self.assertEqual(self.engine.actions,[])

    def test_active_calls_unknown_boot_and_moved_image_refused(self):
        self.life.select(self.second,1,True)
        for attr,value in (("calls",1),("invalid",True),("image_moved",True)):
            original=getattr(self.engine,attr);setattr(self.engine,attr,value)
            with self.assertRaises(Refused):apply_selected(self.life,self.engine,2,True)
            self.assertEqual(self.engine.actions,[])
            setattr(self.engine,attr,original)

    def test_apply_verify_idempotent_and_rollback(self):
        self.life.select(self.second,1,True)
        with self.assertRaises(Refused):verify_current(self.life,self.engine,2)
        result=apply_selected(self.life,self.engine,2,True)
        self.assertEqual(result["status"],"applied-verified");self.assertEqual(result["snapshot"],self.second)
        self.assertTrue(verify_current(self.life,self.engine,2)["running_engine_verified"])
        self.assertEqual(apply_selected(self.life,self.engine,2,True)["status"],"already-applied")
        self.assertEqual(len(self.engine.actions),1)
        self.life.rollback(2,True)
        self.assertEqual(apply_selected(self.life,self.engine,3,True)["snapshot"],self.first)
        self.assertEqual(len(self.engine.actions),2)
        self.assertEqual(self.life.status()["generation"],3)

    def test_exact_publisher_scope_required(self):
        with self.assertRaises(Refused):verify_current(self.life,self.engine,1,expected_scope={"999"})
        self.assertEqual(verify_current(self.life,self.engine,1,expected_scope={"101"})["snapshot"],self.first)

    def test_waits_for_registration_without_recreating_again(self):
        self.life.select(self.second,1,True)
        self.engine.upstream=0
        ticks=[]
        def sleep(seconds):
            ticks.append(seconds)
            self.engine.upstream=1
        result=apply_selected(self.life,self.engine,2,True,sleep=sleep)
        self.assertEqual(result["status"],"applied-verified")
        self.assertEqual(ticks,[2])
        self.assertEqual(len(self.engine.actions),1)

    def test_refuses_engine_replacement_during_wait(self):
        self.life.select(self.second,1,True)
        self.engine.upstream=0
        def sleep(_):
            self.engine.upstream=1
            self.engine.id="d"*64
            self.engine.started="unexpected"
        with self.assertRaises(Refused):apply_selected(self.life,self.engine,2,True,sleep=sleep)
        self.assertEqual(len(self.engine.actions),1)

    def test_failure_does_not_implicitly_rollback_or_retry(self):
        self.life.select(self.second,1,True);self.engine.fail=True
        with self.assertRaises(Refused):apply_selected(self.life,self.engine,2,True)
        self.assertEqual(len(self.engine.actions),1)
        self.assertEqual(self.life.status()["current"],self.second)
        self.assertEqual(self.life.status()["previous"],self.first)

    def test_newly_selected_capsule_cannot_activate_after_expiry(self):
        now=int(time.time())
        cap=self.life.stage_document(config("104"),"d"*32,1,now+60)["snapshot"]
        self.life.select(cap,1,True)
        with patch("branch_apply.time.time",return_value=now+61):
            with self.assertRaises(Refused):apply_selected(self.life,self.engine,2,True)
        self.assertEqual(self.engine.actions,[])

    def test_marker_exact_files_and_no_extra(self):
        hashes={"pjsip.conf":"a"*64,"extensions.conf":"b"*64}
        raw="\n".join(value+"  /etc/asterisk/"+name for name,value in hashes.items())
        self.assertEqual(marker(raw),hashes)
        for bad in (raw.splitlines()[0],raw+"\n"+raw,raw.replace("extensions.conf","secret.conf"),raw.replace("  /"," /")):
            with self.assertRaises(Refused):marker(bad)

class DockerInspectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.tls=self.root/"tls";self.tls.mkdir()
        for name in TLS.values():(self.tls/name).write_text("synthetic")
        self.folder=self.root/"snapshot";self.folder.mkdir()
        self.cid="a"*64;self.image="sha256:"+"b"*64
        self.row={"Id":self.cid,"Image":self.image,"Config":{"Image":"pbx-test-gateway","Labels":{
          "com.docker.compose.project":"pbx-test","com.docker.compose.service":"gateway"}},
          "HostConfig":{"NetworkMode":"host"},"State":{"Running":True,"StartedAt":"fixture","Health":{"Status":"healthy"}},
          "Mounts":[{"Type":"bind","RW":False,"Destination":dst,"Source":str(self.folder/name)} for dst,name in CONFIG.items()]+
          [{"Type":"bind","RW":False,"Destination":dst,"Source":str(self.tls/name)} for dst,name in TLS.items()]}
        self.commands=[]
        def runner(args,env,timeout):
            self.commands.append((args,env,timeout))
            if args[0]=="compose" and "ps" in args:return self.cid
            if args[0]=="inspect":return json.dumps([self.row])
            if args[:2]==["image","inspect"]:return json.dumps([{"Id":self.image}])
            if args[0]=="compose" and "up" in args:return ""
            raise AssertionError(args)
        self.engine=DockerGateway("pbx-test",self.tls,runner)
    def test_exact_inspection_and_recreate_flags(self):
        info=self.engine.inspect(self.folder);self.engine.check_image(info);self.engine.recreate(self.folder)
        args,env,timeout=self.commands[-1]
        self.assertIn("--no-build",args);self.assertIn("--no-deps",args)
        self.assertEqual(args[args.index("--pull")+1],"never")
        self.assertEqual(env["PBX_BRANCH_CONFIG_DIR"],str(self.folder))
        self.assertNotIn("DOCKER_HOST",env)
        self.assertEqual(timeout,150)
    def test_wrong_mount_and_label_refused(self):
        self.row["Mounts"][0]["RW"]=True
        with self.assertRaises(Refused):self.engine.inspect(self.folder)
        self.row["Mounts"][0]["RW"]=False
        self.row["Config"]["Labels"]["com.docker.compose.project"]="wrong"
        with self.assertRaises(Refused):self.engine.inspect(self.folder)
