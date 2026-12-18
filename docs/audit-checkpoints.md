# Offline signed audit checkpoints

This optional operator tool produces a signed snapshot of the retained configuration/account activity audit records (at most 1,000, not an unlimited history). It does not modify the database, use the admin API, send telemetry, or run a listening service. The one-shot Compose service has no network interface other than loopback, a read-only root filesystem, no Linux capabilities, a read-only state volume, and a read-only bind mount for an operator-held Ed25519 private key. The running admin and Asterisk services never receive the signing key.

The checkpoint includes an explicit deployment label, recorded current draft revision, creation time, public-key SHA-256 fingerprint, row IDs/time/action/revision/actor/subject and a signature over canonical JSON. These fields can contain sensitive organizational metadata; encrypt the exported checkpoint at rest and limit access. No credentials or entire configuration are included. The database's audit event producers must continue to avoid putting secrets in these fields.

## Key setup and Windows export

Use a dedicated signing key and a secure directory **outside** the repo, state volume and image build contexts. On a trusted workstation with Python and the repository's pinned cryptography dependency installed, generate the key once:

```powershell
python backend/audit_checkpoint.py keygen --private C:\PBX-Audit\signing.pem --public C:\PBX-Audit\verify.pem
```

Create the directory and secure its Windows ACL first; the generated private key is **not password-encrypted** and must be restricted to the responsible operator and the Docker Desktop mount mechanism. POSIX key generation requests mode 0600. Never add the private key to source control or share it with the verification party. Keep the public-key fingerprint through a separate trusted channel, and retain it outside the PBX. The tool refuses to overwrite existing key files. A separate authorized offline key custodian is preferable.

From the PBX repository directory in PowerShell, with an existing state volume and a trusted build:

```powershell
$env:PBX_AUDIT_INSTANCE = 'pbx-main'
$env:PBX_AUDIT_KEY_FILE = 'C:\PBX-Audit\signing.pem'
docker compose -f compose.yaml -f compose.audit.yaml --profile audit build audit-checkpoint
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$target = "C:\PBX-Audit\checkpoint-$stamp.json"
docker compose -f compose.yaml -f compose.audit.yaml --profile audit run --rm --no-deps -T audit-checkpoint | Out-File -FilePath $target -Encoding utf8 -NoClobber
if ($LASTEXITCODE -ne 0) { throw 'Audit checkpoint export failed; do not trust the output.' }
```

The base Compose project must match the running PBX project name; do not point at a different project's volume. Run only the one-shot signer, not an unrestricted compose startup. The mount must be readable to backend UID 10001; do not make your actual private key world-readable to work around a permissions error. Move the verified output to independently controlled secure storage. The signer fails if a consistent read cannot be obtained, the audit table has unexpected ID gaps, or the bounded records exceed validation limits. No recovery procedure deletes or recreates evidence automatically.

## Independent offline verification

Use the trusted public key (never trust a public key supplied by an unverified checkpoint). Run on a trusted workstation, with the same verifier source and dependency:

```powershell
python backend/audit_checkpoint.py verify --checkpoint C:\PBX-Audit\checkpoint-20261217-120000.json --public C:\PBX-Audit\verify.pem --instance pbx-main
python backend/audit_checkpoint.py compare --previous C:\PBX-Audit\checkpoint-20261217-120000.json --current C:\PBX-Audit\checkpoint-20261217-130000.json --public C:\PBX-Audit\verify.pem --instance pbx-main
```

Exit code 0 means signature verification or an overlapping comparison succeeded. Exit 1 means invalid signature, malformed input, mismatched deployment identity or signer, changed/missing previous row, time/revision/sequence regression, or other failure. Exit 2 from compare means there are no overlapping retained rows; continuity cannot be established. Export frequently enough for overlap; a new signing key or restored older database requires an explicitly documented new baseline and separate verification history.

## CI evidence

The disposable native signer step [passed in run 50198658354](https://github.com/WSIQ838/PBX/actions/runs/50198658354): generated a unique temporary key, verified read-only/no-network service configuration, exported signed audit snapshots before and after an auditable lab action, verified their overlap and rejected a modified document. No operational key or database was used.

## Limits

A valid signature authenticates the exported bytes under the selected private key; it does not prove historical rows were accurate before capture. The snapshot has no trusted external timestamp. Comparison detects modifications to overlapping previously signed events and premature removal within the retention window, not changes before the earliest trusted checkpoint or events created and removed between exports. A compromised Docker host or signing key can defeat this protection. It is an evidence and monitoring aid, **not** a tamper-proof or continuously append-only audit system. Independent off-host storage, centralized protected event forwarding/retention, key rotation/revocation procedures and security review remain release tasks.
