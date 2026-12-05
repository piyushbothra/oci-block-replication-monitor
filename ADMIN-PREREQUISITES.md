# Administrator prerequisites

Use this guide to authorize the identity that runs the OCI Block Volume replication monitor. The package applies no IAM policy or cloud-resource change. Existing grants may already meet the requirements.

The operator needs read access to replicas in explicitly configured **destination** compartments, a working OCI CLI identity, network reachability to the destination regional API endpoints, and a writable local checkpoint directory. Creating volumes or configuring replication is a separate activity.

## User or group access

Add the operator to an approved identity-domain group. A starting policy is:

```text
Allow group <IDENTITY_DOMAIN>/<GROUP_NAME> to read volume-family in compartment id <DESTINATION_COMPARTMENT_OCID>
```

Replace the placeholders. Repeat the applicable statement for each destination compartment to be monitored, and place the policy where it has authority over those compartments. The operator does not need permission to create or edit policies. Configuration must explicitly name each compartment to scan, including child compartments; the collector does not perform tenancy or compartment discovery.

This is broader read access than the collector's single API operation needs. It is a starting grant, not a certified minimum-permission policy. A candidate narrower **replacement** is:

```text
Allow group <IDENTITY_DOMAIN>/<GROUP_NAME> to read volume-family in compartment id <DESTINATION_COMPARTMENT_OCID> where request.operation = 'ListBlockVolumeReplicas'
```

Validate the selected grant using the actual monitoring identity. The restricted-operation alternative has not been independently tested with a dedicated restricted identity in our validation environment. OCI allow grants are additive: adding the narrower statement does not reduce an existing broader grant. Review other applicable grants when restricting access.

## Additional access when using Cloud Shell

If the operator cannot already use Cloud Shell, an administrator adds this tenancy-scoped grant:

```text
Allow group <IDENTITY_DOMAIN>/<GROUP_NAME> to use cloud-shell in tenancy
```

Cloud Shell's authenticated CLI uses the signed-in user's permissions. Cloud Shell access alone does not authorize replica reads.

The session must reach every configured destination regional API endpoint. The default Cloud Shell OCI Service Network is limited to the session region. For a single destination, regional launch in that destination is an option. An existing approved network path can also meet the requirement. If the managed Public Network is the approved approach, its additional policy is:

```text
Allow group <IDENTITY_DOMAIN>/<GROUP_NAME> to use cloud-shell-public-network in tenancy
```

This network grant is optional and does not grant access to replicas. The collector uses standard public regional OCI API endpoints and does not support a custom `OCI_CLI_ENDPOINT` override.

Cloud Shell documents persistent home storage for sessions in the tenancy home region. Review the linked region/storage guidance before relying on checkpoint persistence with regional launch. Retain or securely export required checkpoints and reports. Cloud Shell is suitable for supervised monitoring sessions; use a persistent runner for unattended continuous monitoring.

## Alternative: persistent Compute runner

An existing OCI Compute host can use an instance principal instead of a human user's credentials. Create or select a dynamic group scoped to the intended runner. Example matching rule:

```text
ALL {instance.id = '<RUNNER_INSTANCE_OCID>'}
```

Grant that dynamic group destination access:

```text
Allow dynamic-group <DYNAMIC_GROUP_NAME> to read volume-family in compartment id <DESTINATION_COMPARTMENT_OCID>
```

The same operation restriction described above can be considered and tested for this policy. Set `auth` to `instance_principal` in the runner's `config.json`. This alternative does not require Cloud Shell policies or a developer's API key.

Install Python 3.10+ and a suitable OCI CLI on the host, confirm API network reachability, and assign a writable persistent local data directory. Use one scheduled invocation or supervised watch process for that directory. The package does not provision the host, network, dynamic group, or service supervisor. See `README.md` for scheduling, configuration, authentication, and optional container instructions.

## Verify access and agree operational ownership

After the operator configures the destination scopes:

```sh
python3 replication_monitor.py --config config.json --check-config
python3 replication_monitor.py --config config.json --once
```

`--check-config` checks local syntax only. Verify `scan_ok: true` from `--once`, inspect per-scope results, and confirm the expected replicas are returned. A successful empty inventory is not sufficient when replicas are expected. Investigate `NotAuthenticated` and `NotAuthorizedOrNotFound` with the actual identity, region, and compartment.

The current collector needs no metrics-read, Resource Analytics, database, Object Storage, volume creation/update/deletion, replica activation, failover, or IAM-management permissions. Optional report publishing or separate replication setup requires its own reviewed access. Do not grant `manage volume-family` solely to run this monitor.

For continuous operation, agree who owns runner availability, authentication, checkpoint backups, report retention/access, log rotation, and alerts for missed or failed collection. The checkpoint is local; health reports alone are not an independent watchdog. Reports include resource identifiers and names; apply your normal access and sharing controls.

The included policy statements are templates. Live collector validation used an existing authorized Cloud Shell user; it does not certify the sufficiency of a particular restricted policy in another tenancy. See `VALIDATION.md` for tested behavior and remaining validation limits.

## OCI references

- [Core Services IAM policy reference](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/corepolicyreference.htm)
- [Restricting policies by API operation](https://docs.oracle.com/en-us/iaas/Content/Identity/Concepts/policyadvancedfeatures.htm)
- [Cloud Shell IAM, session regions, and storage](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/cloudshellintro.htm)
- [Cloud Shell networking](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/cloudshellintro_topic-Cloud_Shell_Networking.htm)
