"""Qualify actual installed HTTP behavior, ingress, listener cleanup and rollback."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from build_ingress import SHA256, VERSION
from prettynb_profile import Ingress, Site, populate, request, verify


def qualify(manifest, nginx):
    with tempfile.TemporaryDirectory(prefix="asgi-app-", dir="/tmp") as temporary:
        directory = Path(temporary)
        site = Site(manifest, directory / "tcp")
        try:
            site.start()
            authenticated = populate(site)
            scope = request(site.address, "GET", "/__qualification__/scope",
                            headers={"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}).json()
            assert scope["scheme"] == "http" and scope["client"][0] == "127.0.0.1"
            descriptor = site.socket.fileno()
            for backend in ("candidate", "rollback", "candidate"):
                site.stop()
                site.start(backend)
                verify(site, authenticated)
                assert site.socket.fileno() == descriptor
        finally:
            site.close()
        unix = Site(manifest, directory / "unix", unix=True)
        try:
            unix.start()
            assert unix.address.stat().st_mode & 0o777 == 0o600
            with Ingress(nginx, unix.address, directory / "ingress") as ingress:
                authenticated = populate(unix, address=ingress.address)
                forwarded = request(ingress.address, "GET", "/__qualification__/scope",
                                    headers={"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}).json()
                assert forwarded == {"scheme": "http", "client": ["127.0.0.1", 0]}
                unix.stop()
                assert not unix.address.exists()
                unix.start()
                verify(unix, authenticated, address=ingress.address)
        finally:
            unix.close()
        assert not unix.address.exists()
    return {"application_revision": manifest["application_revision"],
            "application_wheel": manifest["application_wheel"], "serving_wheel": manifest["serving_wheel"],
            "locks": manifest["locks"], "ingress": {"version": VERSION, "source_sha256": SHA256},
            "checks": ["installed_without_prior_servers", "bootstrap_and_authentication", "validation_and_auth_errors",
                       "checked_write_conflicts", "large_multipart_upload", "download_head_and_range", "persistent_contact_inbox",
                       "inherited_listener_restart", "prior_stack_rollback_and_return", "nginx_to_unix_listener",
                       "proxy_spoof_refusal", "unix_permissions_and_cleanup"],
            "application_streaming": {"sse": "not_used_by_pinned_application", "websocket": "not_used_by_pinned_application"},
            "deployment": "private_loopback_qualification_only"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--nginx", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    result = qualify(json.loads(arguments.manifest.read_text()), arguments.nginx.resolve())
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"checks": len(result["checks"]), "status": "passed", "application_revision": result["application_revision"]}))
