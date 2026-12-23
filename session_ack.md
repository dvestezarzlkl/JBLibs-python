# Fresh SSH acknowledgement

`session_ack.create_pending_ack()` and `acknowledge_pending()` own the existing one-time token and fresh-transport validation; the application owns its independent rollback. ACK does not itself cancel the rollback.

`build_ssh_ack_commands(username, remote_args, ...)` returns labeled, copy/paste command strings for display only. For example, with a synthetic token and address:

```text
ssh -t -o ControlMaster=no -o ControlPath=none -p 2222 alice@192.0.2.10 "sudo sys_apps ufw AABBCCDD"
```

Run the one-liner from the administrator's client terminal, not the managed server's original SSH session. It requests a fresh transport, executes a single remote command and exits. Root needs no sudo; a non-root account still needs permission to invoke the root-only ACK. An existing SSH configuration, NAT, routing, firewall rules or authentication policy may make some advertised interface/port combinations unreachable. The origin endpoint is preferred if known, not asserted to be externally reachable. Link-local addresses are excluded because their zone identifier belongs to the client. A consumer should preserve the standalone remote command as fallback for externally mapped ports or hostnames. Never store or log live token-bearing command lines; show them only to the operator during the rollback window.

The generator uses the shared read-only SSH port and interface discovery, supports multiple addresses per interface, and accepts only known authentication-selection variants. It never performs network access or changes the existing validation, session metadata or timeout. Unit tests use synthetic addresses and tokens.

Pass `identity_file` when the operator wants to select a key on a Windows client. It adds `-o IdentitiesOnly=yes -i` with a quoted PowerShell path to variants that can use a key. The server does not open the file. The optional value is only used to render the client command. Interactive callers can use `normalize_ssh_ack_identity_file()` before starting a guarded change so an invalid path is rejected before the timer starts. A blank choice uses the client's configured identities.

```text
ssh -t -o ControlMaster=no -o ControlPath=none -o IdentitiesOnly=yes -i 'C:\Users\Alice\SSH keys\dev-vm' -p 2222 alice@192.0.2.10 "sudo sys_apps ssh-ack AABBCCDD"
```
