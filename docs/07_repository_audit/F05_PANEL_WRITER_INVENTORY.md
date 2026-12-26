# F-05 Panel writer inventory

Base commit: f5050b581e42f21203e61eb5a40570ff156e379c
Branch: work/f05-panel-concurrency-remediation

| Operation / entrypoint | Reads | Writes | Shared underlying writer |
|---|---|---|---|
| Discovery / preview | GET list; GET each selected template | none | whitelist API read helpers |
| APPLY | GET list + GET each target; GET read-back | PATCH once per changed UUID | whitelist_api._apply_operations |
| UPDATE | same discovery and full re-read before operation | repeated PATCH | same generic/lifecycle APPLY |
| Generic compensation | GET current; compare before/after image | PATCH saved before-image; GET read-back | whitelist_api._rollback |
| Lifecycle APPLY | all target GETs and read-backs | repeated PATCH, one per changed target | enable_or_update |
| Lifecycle UPDATE | GET target state + subscription settings re-read | repeated template PATCH | enable_or_update |
| DISABLE | GET target images + before-images | repeated restore PATCH; GET verification | disable |
| Recovery | GET all journal target states | repeated compensation PATCH; GET verification | recover_interrupted_lifecycle |
| Recovery compensation | GET exact content; compare journal image | PATCH saved prior image; GET read-back | Recovery worker |
| Reconcile | GET templates and Sidecar | no template PATCH in reconcile commit | _reconcile_snapshot / reconcile_managed_state |
| Action Registry | lifecycle preview/revalidation | indirect lifecycle call | client_whitelist_actions |
| Compatibility API | discovery/preview/action dispatch | indirect lifecycle call | whitelist_api compatibility entrypoints |
| CLI | preview and action registry | indirect lifecycle call | routing CLI |
| Scheduled operations | same Python/action entry points | indirect lifecycle call | no cross-host lease shared |
| Subscription Settings guard | GET subscription settings | PATCH subscription settings | separate resource, not template CAS |

Transport: lib/remnawave_api.py::api_call -> http_json -> urllib.request.Request.

Request headers are the Panel auth/local-proxy headers and ordinary content headers. No response ETag/revision is returned to the template caller. No If-Match/revision request precondition exists in the configured Subscription Template permission contract. No server atomic batch transaction is represented.

Risk classification:
- Local F-02 lease prevents races only between cooperating processes using the same stable local identity/lock root.
- A second API client, Panel browser, a second deployment host or any caller outside that lease can race.
- Content read-back/compensation checks are useful conflict detection, not an atomic compare-and-swap.
- Multi-template updates are multiple independent remote PATCH calls and can partially commit.

No existing Panel writer is silently migrated to speculative headers.
