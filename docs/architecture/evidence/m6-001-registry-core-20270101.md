# NEXA-M6-001 evidence: national node registry live on core, 1 Jan 2027

Host: NEXA Core (DGX Spark, `spark-e531`). Code: `7dcc8c8` (PRs #257 and #258), deployed with `v1/deploy/deploy.sh`.
The health gate passed. The retrieval evaluation gate was not needed, because the retrieval code was unchanged
(`74a4015e7262c9b9`).

## Registration

The four pilot nodes that exist today were registered. Hutjena was adopted because it was enrolled before the
registry existed.

```
E registry add --school core --node spark-e531 --role core
E registry adopt --school hutjena --node tegra-ubuntu
E registry add --school sogeri --node tegra-ubuntu
E registry add --school pomnsoe --node pomnsoe-nexa-server
```

## Fleet status (`E registry`, 10:23 UTC)

```
4 nodes, 4 schools; needs attention: 0; status {'ok': 1, 'planned': 3}; trust {'pending': 4}
STATUS        NODE ID          SCHOOL     HOST           HARDWARE             COHORT  TRUST     LAST   CODE       FLAGS
ok            nxn-a32b98f1fb8e hutjena    tegra-ubuntu   jetson-orin-nx-16gb  pilot   pending   0m     a789deec44 legacy_token
planned       nxn-435898483871 core       spark-e531     dgx-spark            pilot   pending   -      -
planned       nxn-1da8c0b18d1f pomnsoe    pomnsoe-nexa-s jetson-orin-nx-16gb  pilot   pending   -      -
planned       nxn-488ea971f53a sogeri     tegra-ubuntu   jetson-orin-nx-16gb  pilot   pending   -      -
```

## Audit chain (`E registry verify`)

```
OK   {"ok": true, "events": 4, "head": "c31658c4ff8229aa4a77f5b630d92ba11819ec0c2ce275aeb11526cf1ba09540"}
```

## Against the acceptance criteria

| Criterion | Observed |
|---|---|
| A1 every node uniquely identifiable | Four distinct `nxn-` ids. Sogeri and Hutjena both use the host name `tegra-ubuntu` and are still separate records. |
| A2 health and versions without learner data | Hutjena's row shows health `ok`, last report 0 minutes ago and code release `a789deec44`, all read from its own health records. The row contains states and versions only. |
| A3 stale, unknown and untrusted nodes flagged | Hutjena is flagged `legacy_token`: it reports with a school-level token from before per-node enrolment. Its trust is `pending` until it is re-enrolled. |
| A4 onboarding and offboarding auditable | One event per registration, with an unbroken hash chain (4 events). |

## Finding during verification

In the first run (PR #257), Hutjena appeared twice, as `unregistered` and as `never_seen`. Its health records
arrive under the token subject `edge:hutjena`, which has no host name. PR #258 matches such records by the host
name inside the record, and flags the row `legacy_token`.

## Open

- Re-enrol Hutjena with a per-node token (after the 4 Jan demo). Its trust should then read `trusted` and the
  `legacy_token` flag should clear. This is also the first live run of the full onboarding path.
- Core shows `pending` because core is not enrolled like a school node. Its trust should be shown as
  not-applicable for the `core` role.
- Sogeri and Pomnsoe are enrolled when their rebuild and migration are finished (M5-010 conditions K3 and K4).
  The four further NSOE schools are registered when their nodes are built (K5).
