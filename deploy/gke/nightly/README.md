# GKE lab nightly pause

Active in project `se-project-388112`, cluster `gs-cluster`, region `us-east4`.

- Pause: 8 PM Monday–Friday, America/Chicago.
- Resume: 7 AM Monday–Friday, America/Chicago.
- Friday evening through Monday morning remains paused.
- Targets: deepinstinct, dsx-connect, dsx-connect-bench.

CronJobs live in `dsx-lab-operations`, outside the application namespaces.
Kubernetes control-plane scheduling starts the resume Job even when application
replicas are zero; Autopilot provisions compute for the Job if needed. These jobs
do not depend on a developer computer, GCloud user session, or Cloud Scheduler.

Each Deployment/StatefulSet records its prior desired replica count in
`dsx-connect.io/nightly-replicas` before scaling to zero. Pause retries keep the
original count. Resume restores it, including intentionally zero counts, and
clears the annotation. PostgreSQL and RabbitMQ stop last and start first.
Existing workloads, PVCs, Secrets, and configuration are retained. This is not a
backup; normal shutdown/recovery semantics still apply to in-flight processing.
The DPA CPU HPA is implicitly inactive while its target has zero desired replicas.
No system namespace is changed.

The operations account can only get/list/patch Deployments and StatefulSets in the
three target namespaces. It has no Secret-read or volume-deletion permissions.
The image is pinned by digest. Failed jobs retry up to three times, have a
25-minute deadline, and retain recent failure history. Completed job pods expire
after one day and do not keep compute running. Cold startup may take several
minutes after 7 AM. Autopilot node removal has an idle delay; persistent disks and
any applicable control-plane charges continue.

Apply updates:

```bash
kubectl --context gke_se-project-388112_us-east4_gs-cluster apply -f deploy/gke/nightly/schedule.yaml
```

Check schedules and run history:

```bash
kubectl --context gke_se-project-388112_us-east4_gs-cluster -n dsx-lab-operations get cronjobs,jobs
```

To resume early, create a one-off Job from `nightly-resume` using a unique name.
To keep an evening session running, suspend `nightly-pause` before 8 PM, then
unsuspend it when finished. Do not run pause and resume simultaneously. Deploying
or manually scaling an application after the pause can start it again; the
schedules are daily actions, not a continuous enforcement policy.

Validation exercises replica preservation, zero counts, repeated pause/resume,
and dependency ordering against a fake API. The in-cluster `nightly-validation`
Job uses action `check`: it lists live targets and submits only server dry-run
patches, testing permissions without changing running workloads. No disruptive
full stop/start test was run during the user's demo window. DPA already had
ImagePullBackOff before schedule installation; resuming replicas cannot repair
that unrelated image issue.
