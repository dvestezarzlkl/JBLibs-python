# JBLibs Desired-State Core

The Desired-State Core is the reusable parser/model/planning layer for declarative
host configuration. It intentionally does not know about SysApps Hub, databases,
menus, or remote command execution.

## Architecture

```text
source document
    -> parser / validation
    -> typed DesiredStateDocument
    -> target matching
    -> HandlerRegistry
    -> handler inspect/plan
    -> Plan / Change list
```

SysApps owns the later orchestration boundary:

```text
validate -> plan -> preview/diff -> guarded apply -> verify -> rollback/audit
```

The Hub may distribute versioned desired state. It is not a remote shell.

## Typed format v1

The primary core contract is a typed object (or strict JSON) using
`format="jb-desired-state"`, `version=1`.

```json
{
  "format": "jb-desired-state",
  "version": 1,
  "metadata": {
    "name": "admin baseline"
  },
  "targets": [
    {
      "selectors": [
        {"kind": "device", "value": "host-a"},
        {"kind": "regex", "value": "^vpn-", "flags": "i"}
      ],
      "operations": [
        {
          "id": "admin.ensure",
          "capability": "user",
          "action": "ensure",
          "subject": "dvestezar",
          "params": {
            "groups": ["sudo"]
          }
        }
      ]
    }
  ],
  "resources": {
    "ssh-key": {
      "encoding": "text",
      "value": "ssh-ed25519 AAAA..."
    },
    "binary-file": {
      "encoding": "base64",
      "value": "..."
    },
    "secret": {
      "encoding": "reference",
      "value": "vault://identity/example"
    }
  }
}
```

Unknown top-level fields, target fields and operation fields fail closed.

Resources support:

- `text` - inline UTF-8 data;
- `base64` - validated inline bytes;
- `reference` - opaque external reference; the core does not resolve or expose it.

Secrets should use external references. Do not put private keys, passwords, TOTP
secrets, or tokens in ordinary desired-state inventory.

## Targets

- `all`
- exact `device`
- `regex` with optional `i` and `m` flags

Multiple matching target blocks are additive and preserve source order.

## Handler contract

A handler owns one capability, e.g. `user`, `file`, `systemd.service`.
The core passes matching operations to the registered handler. A handler returns
only a tuple of typed `Change` records. Unknown capabilities fail closed.

`ChangeRisk` is one of:

- `safe`
- `guarded`
- `destructive`

The core Planner does not mutate the host. Apply/verify/rollback orchestration
belongs to the consumer (SysApps in the first implementation).

## Historical cfg_agent_executor v1

`legacy_v1.parse_legacy()` recognizes the useful structural part of the 2025
prototype:

- `*a` - all hosts;
- `**device_id` - exact host;
- `??/regex/i` - regex target;
- operation/directive tokens such as `=u`, `=d`, `+ssh`, `!d`;
- `__res__` followed by named base64 resources.

Legacy instructions are intentionally preserved as opaque structured tokens.
Mapping old opcodes to modern typed capabilities will be explicit and versioned,
rather than embedding historical ambiguity into the new core.
