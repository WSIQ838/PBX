"""Read-only local diagnostic for the operator-run apply helper. Prints no credentials."""
import json
import os
from pathlib import Path
import sqlite3
from contextlib import closing
from config import Network
from engine_status import deployment_status


def main():
    directory=Path(os.environ.get("PBX_STATE_DIR","/state"))
    with closing(sqlite3.connect((directory/"pbx.sqlite3").as_uri()+"?mode=ro",uri=True)) as conn:
        draft=conn.execute("SELECT revision FROM settings WHERE id=1").fetchone()[0]
    network=Network(external_host=os.environ.get("PBX_EXTERNAL_HOST",""),
                    sip_port=int(os.environ.get("PBX_SIP_PORT","5060")),
                    sip_security=os.environ.get("PBX_SIP_SECURITY","udp"),
                    docker_subnet=os.environ.get("PBX_DOCKER_SUBNET","172.29.88.0/24"),
                    ice_container_ip=os.environ.get("PBX_ICE_CONTAINER_IP",""),
                    ice_media_ip=os.environ.get("PBX_ICE_MEDIA_IP",""))
    result=deployment_status(Path("/telemetry/status.txt"),Path(os.environ.get("PBX_GENERATED_DIR","/generated")),
                             draft,network.model_dump())
    print(json.dumps(result))


if __name__=="__main__":
    main()
