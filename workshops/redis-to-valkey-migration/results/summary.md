# Redis OSS 7.2 to Valkey migration matrix

502 of 576 runs matched every key (type, TTL, value, stream groups).

## By strategy and Valkey version

Each cell: runs that matched / runs, across topologies, TLS and ACL.

| Strategy | 7.2 | 8.0 | 8.1 | 9.0 | 9.1 | 9.2 |
|---|---|---|---|---|---|---|
| native | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| rdb | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| riot | 12/12 | 11/12 | 12/12 | 12/12 | 12/12 | 11/12 |
| riot-struct | 0/12 | 0/12 | 0/12 | 0/12 | 0/12 | 0/12 |
| riot-live | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| shake-sync | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| shake-scan | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| shake-rdb | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |

## By topology, TLS and ACL

Each cell: Valkey versions that matched / versions run.

| Topology | TLS | ACL | native | rdb | riot | riot-struct | riot-live | shake-sync | shake-scan | shake-rdb |
|---|---|---|---|---|---|---|---|---|---|---|
| standalone | off | off | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| standalone | off | on | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| standalone | on | off | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| standalone | on | on | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| sentinel | off | off | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| sentinel | off | on | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| sentinel | on | off | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| sentinel | on | on | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| cluster | off | off | 6/6 | 6/6 | 4/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| cluster | off | on | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| cluster | on | off | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| cluster | on | on | 6/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 | 6/6 | 6/6 |

## Runs that did not match

| Topology | TLS | ACL | Valkey | Strategy | Result | Cause |
|---|---|---|---|---|---|---|
| standalone | off | off | 7.2 | riot-struct | MISMATCH | `problems: value 3,330` |
| standalone | off | off | 8.0 | riot-struct | MISMATCH | `problems: value 3,331` |
| standalone | off | off | 8.1 | riot-struct | MISMATCH | `problems: value 3,330` |
| standalone | off | off | 9.0 | riot-struct | MISMATCH | `problems: value 3,328` |
| standalone | off | off | 9.1 | riot-struct | MISMATCH | `problems: value 3,326` |
| standalone | off | off | 9.2 | riot-struct | MISMATCH | `problems: value 3,325` |
| standalone | off | on | 7.2 | riot-struct | MISMATCH | `problems: value 3,326` |
| standalone | off | on | 8.0 | riot-struct | MISMATCH | `problems: value 3,328` |
| standalone | off | on | 8.1 | riot-struct | MISMATCH | `problems: value 3,329` |
| standalone | off | on | 9.0 | riot-struct | MISMATCH | `problems: value 3,331` |
| standalone | off | on | 9.1 | riot-struct | MISMATCH | `problems: value 3,324` |
| standalone | off | on | 9.2 | riot-struct | MISMATCH | `problems: value 3,332` |
| standalone | on | off | 7.2 | riot-struct | MISMATCH | `problems: value 3,327` |
| standalone | on | off | 8.0 | riot-struct | MISMATCH | `problems: value 3,327` |
| standalone | on | off | 8.1 | riot-struct | MISMATCH | `problems: value 3,333` |
| standalone | on | off | 9.0 | riot-struct | MISMATCH | `problems: value 3,326` |
| standalone | on | off | 9.1 | riot-struct | MISMATCH | `problems: value 3,330` |
| standalone | on | off | 9.2 | riot-struct | MISMATCH | `problems: value 3,329` |
| standalone | on | on | 7.2 | riot-struct | MISMATCH | `problems: value 3,324` |
| standalone | on | on | 8.0 | riot-struct | MISMATCH | `problems: value 3,330` |
| standalone | on | on | 8.1 | riot-struct | MISMATCH | `problems: value 3,327` |
| standalone | on | on | 9.0 | riot-struct | MISMATCH | `problems: value 3,328` |
| standalone | on | on | 9.1 | riot-struct | MISMATCH | `problems: value 3,329` |
| standalone | on | on | 9.2 | riot-struct | MISMATCH | `problems: value 3,329` |
| sentinel | off | off | 7.2 | riot-struct | MISMATCH | `problems: value 3,329` |
| sentinel | off | off | 8.0 | riot-struct | MISMATCH | `problems: value 3,324` |
| sentinel | off | off | 8.1 | riot-struct | MISMATCH | `problems: value 3,325` |
| sentinel | off | off | 9.0 | riot-struct | MISMATCH | `problems: value 3,325` |
| sentinel | off | off | 9.1 | riot-struct | MISMATCH | `problems: value 3,332` |
| sentinel | off | off | 9.2 | riot-struct | MISMATCH | `problems: value 3,328` |
| sentinel | off | on | 7.2 | riot-struct | MISMATCH | `problems: value 3,332` |
| sentinel | off | on | 8.0 | riot-struct | MISMATCH | `problems: value 3,330` |
| sentinel | off | on | 8.1 | riot-struct | MISMATCH | `problems: value 3,329` |
| sentinel | off | on | 9.0 | riot-struct | MISMATCH | `problems: value 3,332` |
| sentinel | off | on | 9.1 | riot-struct | MISMATCH | `problems: value 3,330` |
| sentinel | off | on | 9.2 | riot-struct | MISMATCH | `problems: value 3,331` |
| sentinel | on | off | 7.2 | riot-struct | MISMATCH | `problems: value 3,326` |
| sentinel | on | off | 8.0 | riot-struct | MISMATCH | `problems: value 3,332` |
| sentinel | on | off | 8.1 | riot-struct | MISMATCH | `problems: value 3,326` |
| sentinel | on | off | 9.0 | riot-struct | MISMATCH | `problems: value 3,328` |
| sentinel | on | off | 9.1 | riot-struct | MISMATCH | `problems: value 3,332` |
| sentinel | on | off | 9.2 | riot-struct | MISMATCH | `problems: value 3,330` |
| sentinel | on | on | 7.2 | riot-struct | MISMATCH | `problems: value 3,327` |
| sentinel | on | on | 8.0 | riot-struct | MISMATCH | `problems: value 3,326` |
| sentinel | on | on | 8.1 | riot-struct | MISMATCH | `problems: value 3,326` |
| sentinel | on | on | 9.0 | riot-struct | MISMATCH | `problems: value 3,327` |
| sentinel | on | on | 9.1 | riot-struct | MISMATCH | `problems: value 3,325` |
| sentinel | on | on | 9.2 | riot-struct | MISMATCH | `problems: value 3,332` |
| cluster | off | off | 7.2 | riot-struct | MISMATCH | `problems: value 3,332` |
| cluster | off | off | 8.0 | riot-struct | MISMATCH | `problems: value 3,325` |
| cluster | off | off | 8.0 | riot | MISMATCH | `problems: missing 20,001` |
| cluster | off | off | 8.1 | riot-struct | MISMATCH | `problems: missing 12, value 3,326` |
| cluster | off | off | 9.0 | riot-struct | MISMATCH | `problems: value 3,324` |
| cluster | off | off | 9.1 | riot-struct | MISMATCH | `problems: value 3,326` |
| cluster | off | off | 9.2 | riot-struct | MISMATCH | `problems: value 3,327` |
| cluster | off | off | 9.2 | riot | MISMATCH | `problems: missing 20,001` |
| cluster | off | on | 7.2 | riot-struct | MISMATCH | `problems: value 3,326` |
| cluster | off | on | 8.0 | riot-struct | MISMATCH | `problems: missing 1, value 3,329` |
| cluster | off | on | 8.1 | riot-struct | MISMATCH | `problems: value 3,332` |
| cluster | off | on | 9.0 | riot-struct | MISMATCH | `problems: missing 1, value 3,329` |
| cluster | off | on | 9.1 | riot-struct | MISMATCH | `problems: missing 1, value 3,329` |
| cluster | off | on | 9.2 | riot-struct | MISMATCH | `problems: value 3,327` |
| cluster | on | off | 7.2 | riot-struct | MISMATCH | `problems: value 3,329` |
| cluster | on | off | 8.0 | riot-struct | MISMATCH | `problems: value 3,330` |
| cluster | on | off | 8.1 | riot-struct | MISMATCH | `problems: value 3,328` |
| cluster | on | off | 9.0 | riot-struct | MISMATCH | `problems: value 3,333` |
| cluster | on | off | 9.1 | riot-struct | MISMATCH | `problems: value 3,327` |
| cluster | on | off | 9.2 | riot-struct | MISMATCH | `problems: value 3,330` |
| cluster | on | on | 7.2 | riot-struct | MISMATCH | `problems: value 3,330` |
| cluster | on | on | 8.0 | riot-struct | MISMATCH | `problems: value 3,322` |
| cluster | on | on | 8.1 | riot-struct | MISMATCH | `problems: value 3,331` |
| cluster | on | on | 9.0 | riot-struct | MISMATCH | `problems: value 3,329` |
| cluster | on | on | 9.1 | riot-struct | MISMATCH | `problems: value 3,329` |
| cluster | on | on | 9.2 | riot-struct | MISMATCH | `problems: value 3,329` |
