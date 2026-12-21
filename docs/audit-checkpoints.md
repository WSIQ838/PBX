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

## Independent off-host receipt archive

The optional `tools/audit_archive.py` utility runs on a separately controlled
collector workstation with the pinned cryptography dependency. It accepts
a signed document through a protected local staging directory; it does not
open a listener, retrieve documents, require any PBX password or accept a
signing key. Use your independently authenticated, access-controlled transfer
mechanism to stage each checkpoint. Do not mount the collector archive in the
PBX Docker host or share the collector credentials with that host.

The collector requires the expected deployment label and the independently
pinned public key. It refuses nonempty gaps in retained history, changed
overlapping rows, time/revision/sequence regression, incomplete signatures and
documents older than 15 minutes or more than two minutes in the future relative
to its UTC clock. Initialize once, explicitly, with a recent signed **nonempty**
baseline. Existing archives cannot be overwritten by init. Create an encrypted
protected directory before running. The archive contains actual sensitive signed
audit documents (not just hashes).

Example from the trusted source checkout on the **collector**, with example
protected file paths:

```powershell
python .\tools\audit_archive.py init --archive C:\ProtectedAudit\archive.sqlite3 --checkpoint C:\ProtectedAudit\first.json --public C:\ProtectedAudit\verify.pem --instance pbx-main
```

The command prints only an acceptance receipt with sequence and SHA-256 hash.
Retain that pair in a separately protected independent log. Before each
append, supply the **latest independently retained** receipt, not a hash read
from the collector database itself:

```powershell
python .\tools\audit_archive.py append --archive C:\ProtectedAudit\archive.sqlite3 --checkpoint C:\ProtectedAudit\next.json --public C:\ProtectedAudit\verify.pem --instance pbx-main --expected-sequence 1 --expected-hash $trustedReceiptHash
```

Here `$trustedReceiptHash` is the actual hash independently retained from
sequence 1 (advance both arguments for subsequent checkpoints). The
transaction refuses an anchor that is not the current tip. Identical accepted
bytes are idempotent when the current anchor is supplied; changed snapshots
must have strictly advancing creation time and overlapping signed records.
Store every returned receipt independently before advancing again.

Full verification streams the archive from its baseline, verifies every
signature, compares overlapping records, reconstructs the hash chain and
checks the independently retained anchor. It will accept a longer valid chain
anchored to an earlier trusted receipt, but cannot accept an archive shorter
than the anchor:

```powershell
python .\tools\audit_archive.py verify --archive C:\ProtectedAudit\archive.sqlite3 --public C:\ProtectedAudit\verify.pem --instance pbx-main --expected-sequence 2 --expected-hash $trustedLatestReceiptHash
```

Exit 0 means success (or an exact current replay); exit 1 means rejection.
If an append completed but the returned receipt was lost, independently
verify from the previously retained anchor, review the verified new tip,
and retain it before resuming. Stop and investigate failures; do not
automatically reinitialize or skip disjoint evidence. A key rotation,
disjoint epoch or intentional database rollback requires a separately
documented independent baseline and preserved old archive.

Use a separate scheduler to produce and transport frequent checkpoints,
monitor collector exit codes and backup the protected archive. No deployment,
scheduler, transport, notification or storage-retention policy is installed
by this tool. SQLite transaction and mutation guards protect against ordinary
accidental changes; they are not write-once storage against a privileged
collector administrator. A separately retained receipt is necessary to
detect deliberate truncation or reconstruction, and merely verifying a
collector's own current tip is not independent evidence. Production
immutable/retention-locked storage, monitoring, key custody, clock monitoring
and off-host operations acceptance are still required.

The independent archive's four source tests passed, as did a local signer-to-collector CLI smoke using a disposable audit database. The [native Docker signed-checkpoint and independent archive step](https://github.com/WSIQ838/PBX/actions/runs/50708533333/job/156473519914) also passed at revision `0f888880`: the signed outputs were accepted, the receipt chain was verified and a stale anchor was denied. The broader workflow was still running at the time of this observation.
