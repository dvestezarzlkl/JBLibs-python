# Logrotate

Linux helper `logrotate.py` owns fixed-directive rotation plans for literal log
paths. It never accepts scripts, shell directives, wildcards or service restarts.
The caller selects verified logs, forbidden paths (for example status files),
serializes Apply and obtains the operator's confirmation.

```python
policy = LogrotatePolicy((Path('/var/log/example/server.log'),))
plan = review_logrotate(Path('/etc/logrotate.d/example'), policy,
                       forbidden=(Path('/var/log/example/status.log'),))
preview = dry_run_logrotate(plan)
# Show policy, plan.conflicts, free_bytes/required_bytes and preview; confirm.
apply_logrotate(plan)
```

`LogrotatePolicy` defaults to daily rotation, 14 retained copies and a 10 MiB
maximum evaluated when the system's logrotate job runs. It enables compression,
delayed compression, missingok, notifempty and copytruncate. No new scheduler
is installed by this helper. `logrotate` must be installed by the application.

Review refuses an unmanaged destination, writable/untrusted files, symlinks,
protected file identities and competing policies, including matching globs.
`audit_paths` defaults to `/etc/logrotate.conf` and `/etc/logrotate.d`.
Capacity accounts for copying and compressing the current log. No file content
is read merely to determine its size. `inspect_managed_path()` in `managed_fs`
provides no-follow `ManagedPathInfo` for that purpose; it is not a rollback
snapshot.

Dry-run executes `logrotate --debug --state /dev/null` against a temporary
configuration. Apply rechecks the exact config snapshot, repeats the audit and
dry-run, writes through `managed_fs` and verifies the result. Failure restores
only an unchanged file written by this operation.

`copytruncate` preserves the log descriptor without restarting the writer. As
documented by logrotate, entries written between the copy and truncation can
be lost. Applications requiring lossless rotation need a separately designed
writer-specific reopen protocol; they must not silently add a restart hook.
