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

## Optional private signed-checkpoint transfer

The new `tools/audit_transport.py` provides a narrowly scoped transport to
an independently controlled Linux collector. The collector runs only a
loopback mutually authenticated TLS intake, reached through an approved
private TCP tunnel. It has the independently pinned Ed25519 **public** key,
never the PBX signing key or any PBX API/database credential. A separate
dedicated client CA is required; use a server certificate with IP SAN
`127.0.0.1`, server-auth usage and a separate trusted client-auth
certificate for the sending process. Do not expose the intake publicly,
allow untrusted clients via a broad CA, disable verified TLS, or mount the
collector database or receipt storage on the PBX host.

On the separately administered Linux collector, create a dedicated
owner-only (0700) directory on protected encrypted storage. Only one
intake process should use the directory. Review the source checkout and
install the pinned cryptography dependency; use protected paths:

```bash
python3 tools/audit_transport.py receive --instance pbx-main   --staging /protected/audit/incoming --public /protected/audit/verify.pem   --cert /protected/tls/intake-server.pem --key /protected/tls/intake-server-key.pem   --client-ca /protected/tls/dedicated-client-ca.pem --port 9184
```

On the PBX operator host, independently create the signed checkpoint as
described above. Forward the collector's loopback listener through the
approved tunnel to the sender's local port (example 9184). Send the
protected signed file, with the independently trusted server CA and
sender's own client certificate:

```powershell
python .\tools\audit_transport.py send --instance pbx-main --checkpoint 'C:\ProtectedAudit\next.json' --public 'C:\ProtectedAudit\verify.pem' --origin 'https://127.0.0.1:9184' --cert 'C:\PBX-Secrets\audit-client.pem' --key 'C:\PBX-Secrets\audit-client-key.pem' --server-ca 'C:\PBX-Secrets\audit-intake-server-ca.pem'
```

The sender validates signature, expected deployment, freshness and bounded
document size before transmission, connects only to the explicit forwarded
loopback address without redirects or proxy, and verifies the returned
canonical-document SHA-256 against its own. The collector independently
checks these properties, stages only the exact validated signed document
as `audit-<sha256>.json` using fsynced exclusive publication, and returns
only its digest and staging result. Exact fresh duplicates are idempotent;
changed, mis-scoped, unsigned, stale, untrusted or oversized inputs are
refused. A bounded spool of 512 files refuses further publication until
the custodian processes existing evidence; it never automatically deletes
any document. Unexpected or partial files require investigation.

A staging receipt is **not** an independent archive receipt. After staging,
the collector custodian still invokes the existing archive init/append
or verify procedure using the independently retained tip and pinned key,
retains the resulting archive receipt independently, and only then handles
the redundant staged copy according to approved retention policy.
The transport does not advance the archive, auto-reinitialize an epoch,
or provide write-once storage, external scheduling, remote control or
a public webhook. The focused tests use actual mutually authenticated
loopback TLS, wrong-CA and signer refusal, exact deduplication, freshness,
protected directory and staging bound. Real off-host tunnel, independent
anchor storage, continuous scheduling/monitoring and retention-locked
storage acceptance remain operational tasks.

## Optional independent collector archive drain

The intake remains staging-only. On the independently administered Linux
collector, `tools/audit_drain.py` can process the protected staged documents
in increasing creation-time order, one new checkpoint per invocation. It
uses the existing signature, overlap, freshness and archive receipt-chain
checks. It never initializes a new archive or trusts the archive's own
unanchored tip. The archive directory, staging directory and the separately
retained receipt directory must be protected, owner-only and disjoint.
For example, place the existing archive in `/protected/archive/audit.sqlite3`,
the staged documents in `/protected/incoming`, and the receipt files in an
independently controlled `/external-receipts/pbx-main` directory supporting
exclusive hard links, atomic publication and directory fsync. Do not give
the PBX host access to either archive or receipt storage.

After the custodian has independently initialized the existing archive
and retained its actual accepted receipt, seed the empty external
receipt directory **once** from that independently retained exact current
sequence and hash. Do not obtain the initial hash from the untrusted
archive itself.

```bash
python3 tools/audit_drain.py seed --archive /protected/archive/audit.sqlite3   --staging /protected/incoming --receipts /external-receipts/pbx-main   --public /protected/verify.pem --instance pbx-main   --expected-sequence 1 --expected-hash "$TRUSTED_RECEIPT_HASH"   --confirm-independent-receipt-storage
```

Invoke the one-shot worker under a protected low-privilege custodian
identity at an approved interval (for example every minute with a
no-overlap policy and bounded execution time):

```bash
python3 tools/audit_drain.py drain --archive /protected/archive/audit.sqlite3   --staging /protected/incoming --receipts /external-receipts/pbx-main   --public /protected/verify.pem --instance pbx-main   --confirm-independent-receipt-storage
```

The spool scan validates one document at a time and retains only its bounded
metadata, re-reading and re-verifying the selected document before append.
It validates the entire archive against the latest independently retained
receipt and refuses a longer/unconfirmed archive tip, unexpected receipt
gap, stale new checkpoint, conflicting timestamp or changed overlap. If
appending succeeds but external receipt publication fails, the next
invocation refuses to advance; an independent custodian must verify from
the last retained receipt and explicitly reconcile the new tip. Never seed
again to bypass this condition. Source documents remain intact on failure.
After verified append and exclusive durable external receipt publication,
the optional `--remove-accepted-staging` removes only exact staged copies
already independently archived; leave it off until the custodian approves
staging cleanup. Nonaccepted documents are never pruned. The worker refuses
unexpected or saturated staging/receipt storage; plan protected capacity,
external retention and review rather than deleting receipts automatically.

The independent receipt directory must truly be external and independently
retained (prefer retention-locked media). A separate local folder alone
cannot defeat a privileged compromised collector. This helper does not
provide WORM guarantees, configure a scheduler, create storage, or send
notifications. Five focused source cases cover explicit seed, ordered append,
accepted-copy cleanup, external scope, stale/tampered staging, selected-document
revalidation and refusal to
advance after an unconfirmed external receipt. Real off-host scheduling,
receipt retention, clock monitoring, and field acceptance remain required.
