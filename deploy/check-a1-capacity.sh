#!/usr/bin/env bash
# Read-only OCI Cloud Shell capacity report. Never creates an instance, changes quotas or prints OCIDs.
set +x
set -Eeuo pipefail
command -v oci >/dev/null || { echo 'Open OCI Cloud Shell in the authenticated Console'; exit 1; }
tenancy="$(python3 - <<'PY'
import os,configparser
p=configparser.ConfigParser(interpolation=None)
p.read(os.path.expanduser(os.environ.get("OCI_CLI_CONFIG_FILE","~/.oci/config")))
profile=os.environ.get("OCI_CLI_PROFILE","DEFAULT")
print(os.environ.get("OCI_CLI_TENANCY") or p.get(profile,"tenancy",fallback=""))
PY
)"
[[ "$tenancy" == ocid1.tenancy.* ]] || { echo 'A1_CAPACITY=UNKNOWN (authenticated tenancy not detected)'; exit 1; }
home="$(oci iam region-subscription list --tenancy-id "$tenancy" --query 'data[?"is-home-region"==`true`]."region-name" | [0]' --raw-output 2>/dev/null)" || { echo 'A1_CAPACITY=UNKNOWN (home region query unavailable)'; exit 1; }
[[ -n "$home" && "$home" != null ]] || { echo 'A1_CAPACITY=UNKNOWN (home region not found)'; exit 1; }
echo "HOME_REGION=$home"
domains="$(oci iam availability-domain list --compartment-id "$tenancy" --region "$home" --query 'data[].name' 2>/dev/null)" || { echo 'A1_CAPACITY=UNKNOWN (availability domains inaccessible)'; exit 1; }
mapfile -t ads < <(printf '%s' "$domains" | python3 -c 'import json,sys;print("\n".join(json.load(sys.stdin)))')
n=0;ready=0;unknown=0
for ad in "${ads[@]}"; do
 n=$((n+1))
 args=(--compartment-id "$tenancy" --region "$home" --availability-domain "$ad")
 if report="$(oci compute compute-capacity-report create "${args[@]}" --shape-availabilities '[{"instanceShape":"VM.Standard.A1.Flex","instanceShapeConfig":{"ocpus":2,"memoryInGBs":12}}]' --query 'data."shape-availabilities"' 2>/dev/null)"; then
   state="$(printf '%s' "$report" | python3 -c 'import json,sys;x=json.load(sys.stdin);print("AVAILABLE" if any(y.get("availability-status")=="AVAILABLE" and (y.get("available-count") is None or y["available-count"]>0) for y in x or []) else "UNAVAILABLE" if x and all(y.get("availability-status") in ("UNAVAILABLE","OUT_OF_CAPACITY") for y in x) else "UNKNOWN")')"
 else state=UNKNOWN; fi
 cores="$(oci limits resource-availability get "${args[@]}" --service-name compute --limit-name standard-a1-core-count --query 'data.available' --raw-output 2>/dev/null || echo UNKNOWN)"
 ram="$(oci limits resource-availability get "${args[@]}" --service-name compute --limit-name standard-a1-memory-count --query 'data.available' --raw-output 2>/dev/null || echo UNKNOWN)"
 printf 'AD_%s HOST_CAPACITY=%s FREE_OCPU_QUOTA=%s FREE_RAM_QUOTA_GB=%s\n' "$n" "$state" "$cores" "$ram"
 if [[ "$state" == AVAILABLE && "$cores" =~ ^[0-9]+$ && "$ram" =~ ^[0-9]+$ ]] && ((cores>=2 && ram>=12));then ready=1
 elif [[ "$state" == UNKNOWN || ! "$cores" =~ ^[0-9]+$ || ! "$ram" =~ ^[0-9]+$ ]];then unknown=1;fi
done
if ((ready));then echo 'A1_CAPACITY=AVAILABLE (point-in-time; still verify Always Free eligibility and storage before launch)'
elif ((unknown)) || ((n==0));then echo 'A1_CAPACITY=UNKNOWN (do not assume unavailable or provision paid resources)'
else echo 'A1_CAPACITY=UNAVAILABLE (requested capacity or quota not available)';fi
