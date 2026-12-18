# 3CX / FreePBX migration and rollback runbook

This is an operator-controlled **plan**, not an unattended migration or production readiness claim. The importer never consumes a proprietary PBX backup, imports passwords, changes carrier accounts, disables services or touches a router. Keep the existing installation intact until the replacement is explicitly accepted. The current PBX supports a single organization, up to 100 phone extensions, and exact explicitly authorized outbound routes, not every legacy feature.

## 1. Inventory and protect the existing system

- Identify the source PBX version, existing service owner, trunks, registration versus IP authentication, number inventory, authorized outbound patterns, caller IDs, emergency arrangements, extension numbers, queues, ring groups, IVRs, call flows, greetings, office times, recordings, voicemail, accounts, device models, provisioning and network/remote endpoint dependencies. Work from approved local exports; don't share real subscriber numbers or secrets in chat, GitHub or test logs.
- For 3CX, use the vendor-supported system backup and retain it securely. Inventory users in Admin → Users; if your version permits an export, inspect its actual headers or prepare an approved two-column inventory. Do not extract SIP secrets or attempt to import a 3CX backup into this project. See [3CX backup/restore](https://www.3cx.com/docs/manual/backup/) and [user administration](https://www.3cx.com/docs/manual/create-extensions/).
- For FreePBX, use its supported backup/restore tools and Bulk Handler export for extension inventory as applicable to the installed version. Confirm the source headers locally; do not load the entire export into the PBX console. See [Sangoma Bulk Handler](https://sangomakb.atlassian.net/wiki/spaces/PG/pages/20840584/PBX%2BGUI%2B-%2BBulk%2BHandler).
- Record the legacy network bindings, service start policy, DNS and firewall configuration, phone registration settings and approved carrier route state. Do not disable or stop the legacy service merely to create a new lab. On Windows, run the new stack's port preflight with distinct lab ports.

## 2. Build isolated target

- Use a separate Compose project, state/config volumes, lab bindings and new recovery token. Start with **no carrier trunks**, no public administration endpoint and no external routes. Never point the lab at a production account or duplicate its registration.
- Save the new lab baseline archive and verify a separate offline recovery drill.
- Export only approved extension numbers and display names into a local file. Run the [explicit-header migration converter](onboarding.md), preview its output and use the atomic extension CSV importer. Phones receive **new** randomly generated credentials; store them once in a protected password manager. Manually configure accounts and least-privilege roles, groups, mailboxes, IVRs, schedules and service codes as supported. Use authorized original greetings or fresh approved recordings only.
- Compare each legacy service to a target feature. Explicitly record unsupported or deliberately changed features; do not silently drop external forwarding, queue failover, emergency routing or phone capabilities.
- Apply the new draft through the controlled apply helper only in an idle disposable lab. Test the isolated internal call path, endpoint authentication, audio, voicemail, menus, queues, private conference behavior, schedules, transfer/parking and restore. Use synthetic numbers, not provider or emergency calls.

## 3. Release gates before any operational switch

- Obtain affirmative sign-off on a current exact-image vulnerability scan, source/dependency/toolchain and licensing review, approved signed desktop package if used, Windows target runtime/preflight and real lab hardware acceptance.
- Verify that backups of the old and new systems restore independently, that credentials and old endpoint settings are recoverable, and that staff have an alternative communication plan.
- Have the carrier approve the exact authentication, failover, number routing, caller ID, spend protection, emergency-call and dispatchable-location arrangements. Do not accept production use until emergency requirements are satisfied and provider-approved acceptance procedures are documented. Never use an actual emergency call for an unapproved test.
- Schedule a maintenance window with authorized owner and provider contacts. Define the maximum acceptable outage and precise rollback triggers (failed inbound/outbound/authentication or audio, emergency capability not verified, unacceptable delay/quality, unexpected billing/security alerts).
- Restore or switch carrier routes and registrations only through the approved provider and source-system process; check whether concurrent registrations are supported. Do not make an unapproved port-forwarding, firewall, DNS or service-start change.

## 4. Controlled cutover and rollback

1. Freeze both configuration inventories, capture current encrypted backups, record exact build revision and approved routing state. Verify no active calls, including queues and conference participants. Preserve existing legacy services, provisioning and accounts.
2. During the authorized window, follow the approved carrier migration instructions and only then reconfigure designated phones. Do not allow simultaneous ownership of the same operational SIP binding or registration unless explicitly supported.
3. Use the agreed provider-authorized acceptance cases with authorized endpoints; monitor state, carrier usage, and audio. Record result, operator, exact date and revision. Keep the legacy environment recoverable.
4. If any rollback trigger is reached, halt further provisioning and new traffic according to the approved maintenance plan. Coordinate carrier route/registration restoration, restore the legacy endpoint settings and prior service start policy, verify legacy operation using approved tests, and record the incident. Never delete volumes, deregister operational credentials or stop a service through this document automatically.
5. Only after independent successful acceptance and owner approval, close the window and plan eventual legacy decommissioning with separately approved retention/disposal of old media, logs and credentials.

The Windows upgrade, carrier switch, emergency acceptance, physical client runtime and live rollback have **not** been performed by this project. The roadmap continues to track them as external acceptance gates.
