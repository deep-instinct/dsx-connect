# From File Analysis to File Protection

A short walkthrough of DSX for Applications (DSXA), the work around a scanning API, and where DSX-Connect fits.

<div class="dsx-presentation" markdown="1">

<nav class="dsx-slide-nav" aria-label="Presentation slides">
<a href="#analysis">1 · Analyze</a><a href="#boundary">2 · Boundaries</a><a href="#application">3 · Integrate</a><a href="#orchestrate">4 · Orchestrate</a><a href="#limits">5 · Limits</a><a href="#choose">6 · Choose</a>
</nav>

<section class="dsx-slide" id="analysis" markdown="1">

<div class="dsx-slide-number">01 / 06 · THE SCANNING ENGINE</div>

## DSXA analyzes the file you give it

<p class="dsx-slide-lead">Your application supplies content. DSXA performs malware analysis and returns the scan result.</p>

```mermaid
flowchart TB
  subgraph customer["Customer provided"]
    direction LR
    app["Application or worker"]
    content["File acquisition and submission"]
    decision["Policy and file handling"]
    app --> content
  end
  subgraph di["Deep Instinct provided"]
    scanner["DSXA scanning API and analysis"]
  end
  content -->|"File content"| scanner
  scanner -->|"Verdict or scan outcome"| decision
  classDef customerNode fill:#fff3df,stroke:#b36b00,color:#362300
  classDef diNode fill:#e2f2ff,stroke:#1676ad,color:#102f45
  class app,content,decision customerNode
  class scanner diNode
```

**Provided by** identifies the software or integration responsibility, not where it is hosted. Deep Instinct software can run in customer-managed infrastructure.


- Submit file bytes through a scanning API, or use a supported scan-by-path workflow.
- Include metadata and protected-entity context where appropriate.
- Consume the verdict, scan details, or errors returned by the selected API.

<p class="dsx-slide-takeaway">The result is an input to your workflow. Someone still has to decide what happens to the file.</p>

[Next: where the boundary sits →](#boundary)

</section>

<section class="dsx-slide" id="boundary" markdown="1">

<div class="dsx-slide-number">02 / 06 · THE INTEGRATION BOUNDARY</div>

## A scanning API is one part of the system

<p class="dsx-slide-lead">Connecting a repository and operating protection around its files requires additional components.</p>

| DSXA provides | The surrounding solution must provide |
| --- | --- |
| Analysis of submitted content | Access to buckets, sites, shares, and application uploads |
| Scan APIs and results | Discovery, enumeration, and monitoring of repository changes |
| Scanner findings and scan status | Durable work queues, bounded concurrency, retries, and cancellation |
| Information for a policy decision | Release, block, quarantine, delete, or another approved action |
| Scan context and details | Repository coverage, job progress, attribution, and operational reporting |

<p class="dsx-slide-takeaway">The DSXA scan call does not, by itself, establish repository coverage or enforce your application's file-handling policy.</p>

[← Previous](#analysis) · [Next: a real application flow →](#application)

</section>

<section class="dsx-slide" id="application" markdown="1">

<div class="dsx-slide-number">03 / 06 · WHAT THE APPLICATION MUST BUILD</div>

## What happens after an upload arrives

<p class="dsx-slide-lead">Calling the scanner is straightforward. Making the complete workflow reliable is the integration work.</p>

```mermaid
flowchart TB
  subgraph customer["Customer provided with direct DSXA integration"]
    source["Applications and repositories"]
    access["Identity, access and file acquisition"]
    work["Queue, retries and concurrency"]
    policy["Policy and outcome handling"]
    action["Release, block or remediate"]
    audit["Workflow state and reporting"]
    source --> access --> work
    policy --> action --> audit
  end
  subgraph di["Deep Instinct provided"]
    sdk["Optional DSXA SDK"]
    dsxa["DSXA analysis"]
    sdk --> dsxa
  end
  work -->|"Submit file"| sdk
  dsxa -->|"Scan result or error"| policy
  classDef customerNode fill:#fff3df,stroke:#b36b00,color:#362300
  classDef diNode fill:#e2f2ff,stroke:#1676ad,color:#102f45
  class source,access,work,policy,action,audit customerNode
  class sdk,dsxa diNode
```

1. **Accept and isolate the file.** Authenticate the caller and prevent premature access to content awaiting a decision.
2. **Acquire and submit content.** Handle credentials, streaming or staging, file-size checks, and scanner connectivity.
3. **Manage work.** Limit concurrency, track requests, retry eligible failures, and recover after restarts.
4. **Apply policy.** Distinguish a clean result from malicious, non-compliant, failed, or unscanned content.
5. **Act and record the outcome.** Release or deliver permitted content, perform supported remediation, and retain evidence.

<p class="dsx-slide-takeaway">A timeout or skipped file needs an explicit policy. It cannot be treated as a clean scan.</p>

The [DSXA SDK](developer/dsxa-sdk.md) simplifies transport and response handling. The caller still owns its queue, concurrency, retries, and cancellation strategy.

[← Previous](#boundary) · [Next: the orchestration layer →](#orchestrate)

</section>

<section class="dsx-slide" id="orchestrate" markdown="1">

<div class="dsx-slide-number">04 / 06 · THE ORCHESTRATION LAYER</div>

## DSX-Connect supplies the reusable workflow

<p class="dsx-slide-lead">Connect repositories once, select protection, and run files through a shared pipeline backed by DSXA.</p>

```mermaid
flowchart TB
  subgraph customer["Customer provided"]
    sources["Business apps<br/>and repositories"]
    ops["Infrastructure and access<br/>Policy choices and operations"]
  end
  subgraph di["Deep Instinct provided software"]
    entry["DSX-Connect<br/>Gateway and connectors"]
    orchestration["DSX-Connect<br/>Jobs and workers"]
    dsxa["DSXA<br/>File analysis"]
    outcomes["DSX-Connect<br/>Policy, actions and results"]
    entry --> orchestration --> dsxa --> outcomes
  end
  sources -->|"Files and events"| entry
  ops -.->|"Deploy and configure"| entry
  outcomes -->|"Delivery or remediation"| sources
  classDef customerNode fill:#fff3df,stroke:#b36b00,color:#362300
  classDef diNode fill:#e2f2ff,stroke:#1676ad,color:#102f45
  class sources,ops customerNode
  class entry,orchestration,dsxa,outcomes diNode
```

**Customer operates and configures the deployment.** DSX-Connect supplies the supported workflow components; repository permissions, capacity, and policy remain customer decisions. The diagram combines upload and repository-protection paths, not a repository-to-repository transfer feature.


- **Connect:** repository adapters handle access, discovery, content reads, and supported events or polling.
- **Orchestrate:** persist jobs and item state, queue work, and execute scanning, policy, remediation, and result stages.
- **Govern:** select protected assets, assign profiles and filters, and track outcomes in the console/API.
- **Integrate applications:** use the File Gateway upload workflow where supported, with delivery governed by policy.

<p class="dsx-slide-takeaway">DSXA supplies analysis. DSX-Connect coordinates the work before and after it.</p>

[Repository monitoring](core-concepts/repository-monitoring.md) · [Full scans](core-concepts/repository-full-scan.md) · [File Gateway](core-concepts/governed-file-movement.md)

[← Previous](#application) · [Next: practical limits →](#limits)

</section>

<section class="dsx-slide" id="limits" markdown="1">

<div class="dsx-slide-number">05 / 06 · LIMITS AND OPERATOR DECISIONS</div>

## Protection has to account for what cannot be scanned

<p class="dsx-slide-lead">Coverage depends on the scanner, the connector, permissions, and the deployed workflow.</p>

| Boundary | What to plan for |
| --- | --- |
| File size and analysis eligibility | Scanner policy, selected API, supported content, and transport limits can prevent a completed analysis. Handle the actual outcome explicitly. |
| Worker capacity | Bound downloads, memory, concurrency, queues, and retry behavior. Adding workers does not remove scanner or repository throttling. |
| Repository access | Credentials must allow the intended discovery, reads, and actions. Filters narrow behavior; they do not grant or revoke provider permissions. |
| Monitoring coverage | Event delivery and polling vary by connector. Discovery does not establish monitoring; existing content needs a baseline scan. |
| Policy and action | Decide what to do with malicious, non-compliant, failed, and unscanned files. Validate quarantine permissions and destinations. |

The current DSX-Connect worker size ceiling defaults to **2 GiB**, configured separately from DSXA policy. Oversized files produce an **unscanned** outcome. This is a DSX-Connect worker setting, not a universal DSXA limit. A dedicated DSX-Connect large-file staging path using `/scan/by_path` remains planned work.

<p class="dsx-slide-takeaway">A successful scan proves analysis of the submitted file. Repository-wide protection also requires verified coverage and completed actions.</p>

[Resource and file-size guidance](dsx-connect-2/deployment/resource-recommendations.md) · [Connector capabilities and limits](dsx-connect-2/deployment/connectors/index.md)

[← Previous](#orchestrate) · [Next: choose your approach →](#choose)

</section>

<section class="dsx-slide" id="choose" markdown="1">

<div class="dsx-slide-number">06 / 06 · CHOOSE THE OWNERSHIP MODEL</div>

## Keep the workflow in your application or share it

| Direct DSXA integration | DSX-Connect with DSXA |
| --- | --- |
| Fits an application with its own file lifecycle and operational controls. | Fits repository protection or applications that need shared file-security orchestration. |
| Your team supplies content and implements queueing, policy, actions, and reporting around the API. | Connectors and workers supply supported repository access and the scan/policy/action pipeline. |
| Your team operates the integration and handles its failure modes. | Your team deploys and sizes the platform, grants access, selects protection, and handles operational exceptions. |

**The enterprise still owns:** identity and permissions, infrastructure, protection policy, application behavior, retention, and operational response. Connector capabilities and release limits still apply. Planned gateway authorization features, repository-to-repository transfer, and console role-based access should not be assumed to be available.

<p class="dsx-slide-takeaway">Choose how much orchestration your team wants to build and operate around DSXA.</p>

[Start with DSXA SDKs](developer/dsxa-sdk.md) · [Explore DSX-Connect architecture](core-concepts/architecture.md) · [Deploy DSX-Connect](dsx-connect-2/deployment/kubernetes-quickstart.md)

[← Previous](#limits) · [Back to the beginning ↑](#analysis)

</section>

</div>
