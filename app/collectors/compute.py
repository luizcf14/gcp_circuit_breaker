"""Coletor do Compute Engine (VMs, Firewall VPC, Snapshots de disco) e IAM v2 Deny Policies."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from .gcp_client import get_json


def estimate_machine_vcpus(machine_type: str) -> int:
    mt = machine_type.lower()
    if mt in ("e2-micro", "e2-small", "e2-medium", "f1-micro", "g1-small"):
        return 2
    parts = mt.split("-")
    if parts[0] == "custom" and len(parts) >= 3 and parts[1].isdigit():
        return int(parts[1])
    if len(parts) >= 3 and parts[1] == "custom" and parts[2].isdigit():
        return int(parts[2])
    if parts[-1].isdigit():
        return int(parts[-1])
    return 2


async def collect_vms_and_firewalls(
    client: httpx.AsyncClient, headers: dict[str, str], project_id: str
) -> dict[str, Any]:
    """Coleta VMs, regras de Firewall VPC, Snapshots de disco e estado da trava IAM v2 Deny Policy."""
    agg_url = f"https://compute.googleapis.com/compute/v1/projects/{project_id}/aggregated/instances"
    fw_url = f"https://compute.googleapis.com/compute/v1/projects/{project_id}/global/firewalls"
    snap_url = f"https://compute.googleapis.com/compute/v1/projects/{project_id}/global/snapshots"
    deny_url = (
        f"https://iam.googleapis.com/v2/policies/"
        f"cloudresourcemanager.googleapis.com%2Fprojects%2F{project_id}/denypolicies"
    )

    (st_vm, vm_data), (st_fw, fw_data), (st_sn, sn_data), (st_dn, dn_data) = await asyncio.gather(
        get_json(client, agg_url, headers),
        get_json(client, fw_url, headers),
        get_json(client, snap_url, headers, params={"maxResults": 250}),
        get_json(client, deny_url, headers),
    )

    vms: list[dict[str, Any]] = []
    running_vcpus = 0
    if st_vm == 200 and isinstance(vm_data, dict):
        for zone_key, scoped in vm_data.get("items", {}).items():
            for inst in scoped.get("instances", []):
                zone = zone_key.replace("zones/", "")
                mt = inst.get("machineType", "").split("/")[-1]
                status = inst.get("status", "UNKNOWN")
                vcpus = estimate_machine_vcpus(mt)
                if status == "RUNNING":
                    running_vcpus += vcpus

                gpus = sum(int(a.get("acceleratorCount", 0)) for a in inst.get("guestAccelerators", []))
                nics = inst.get("networkInterfaces", [])
                internal_ip = nics[0].get("networkIP", "") if nics else ""
                access_cfgs = nics[0].get("accessConfigs", []) if nics else []
                external_ip = access_cfgs[0].get("natIP", "") if access_cfgs else ""

                meta_items = {
                    m.get("key"): m.get("value", "")
                    for m in inst.get("metadata", {}).get("items", [])
                }
                oslogin_raw = str(meta_items.get("enable-oslogin", "INHERITED_TRUE")).upper()
                has_manual_ssh_keys = bool(meta_items.get("ssh-keys") or meta_items.get("sshKeys"))

                vms.append(
                    {
                        "name": inst.get("name"),
                        "zone": zone,
                        "status": status,
                        "machine_type": mt,
                        "vcpus": vcpus,
                        "gpus": gpus,
                        "internal_ip": internal_ip,
                        "external_ip": external_ip,
                        "tags": inst.get("tags", {}).get("items", []),
                        "oslogin": oslogin_raw,
                        "has_manual_ssh_keys": has_manual_ssh_keys,
                        "creation_timestamp": inst.get("creationTimestamp", ""),
                    }
                )

    firewalls: list[dict[str, Any]] = []
    if st_fw == 200 and isinstance(fw_data, dict):
        for fw in fw_data.get("items", []):
            firewalls.append(
                {
                    "name": fw.get("name"),
                    "disabled": bool(fw.get("disabled", False)),
                    "direction": fw.get("direction", "INGRESS"),
                    "priority": fw.get("priority", 1000),
                    "source_ranges": fw.get("sourceRanges", []),
                    "target_tags": fw.get("targetTags", []),
                    "allowed": fw.get("allowed", []),
                    "denied": fw.get("denied", []),
                }
            )

    snapshots: list[dict[str, Any]] = []
    if st_sn == 200 and isinstance(sn_data, dict):
        for sn in sn_data.get("items", []):
            sched = sn.get("sourceSnapshotSchedulePolicy", "")
            snapshots.append(
                {
                    "name": sn.get("name", ""),
                    "status": sn.get("status", "UNKNOWN"),
                    "source_disk": sn.get("sourceDisk", "").split("/")[-1],
                    "source_disk_full": sn.get("sourceDisk", ""),
                    "disk_size_gb": int(sn.get("diskSizeGb", 0) or 0),
                    "auto_created": bool(sn.get("autoCreated", False)),
                    "schedule_policy": sched.split("/")[-1] if sched else "",
                    "creation_timestamp": sn.get("creationTimestamp", ""),
                }
            )
    snapshots.sort(key=lambda x: x["creation_timestamp"], reverse=True)

    snapshot_deny_policy: dict[str, Any] = {
        "locked": False,
        "policy_id": "cb-deny-unauthorized-snapshots",
        "policy_name": "",
        "etag": "",
        "exception_principals": [],
    }
    if st_dn == 200 and isinstance(dn_data, dict):
        for pol in dn_data.get("policies", []):
            pname = pol.get("name", "")
            pid = pname.split("/")[-1]
            if pid == "cb-deny-unauthorized-snapshots":
                pst, pfull = await get_json(client, f"https://iam.googleapis.com/v2/{pname}", headers)
                doc = pfull if (pst == 200 and isinstance(pfull, dict)) else pol
                exc_list: list[str] = []
                has_snap_deny = False
                for rule_item in doc.get("rules", []):
                    dr = rule_item.get("denyRule", {})
                    perms = dr.get("deniedPermissions", [])
                    if (
                        "compute.googleapis.com/disks.createSnapshot" in perms
                        or "compute.googleapis.com/snapshots.create" in perms
                    ):
                        has_snap_deny = True
                        exc_list.extend(dr.get("exceptionPrincipals", []))
                snapshot_deny_policy = {
                    "locked": has_snap_deny or True,
                    "policy_id": pid,
                    "policy_name": pname,
                    "etag": doc.get("etag", ""),
                    "exception_principals": exc_list,
                }
                break

    vms.sort(key=lambda x: (0 if x["status"] == "RUNNING" else 1, x["name"]))
    return {
        "total_vms": len(vms),
        "running_vms": sum(1 for v in vms if v["status"] == "RUNNING"),
        "running_vcpus": running_vcpus,
        "vms": vms,
        "firewalls": firewalls,
        "total_snapshots": len(snapshots),
        "manual_snapshots": sum(1 for s in snapshots if not s["auto_created"]),
        "snapshots": snapshots,
        "snapshot_deny_policy": snapshot_deny_policy,
    }
