# Draft: Configure Agent Skills for Developer Lightspeed for RHDH

> **Documentation status:** Draft for the Red Hat documentation team. The
> commands, object names, and example repository in this draft must be aligned
> with the supported RHDH release before publication.

Agent Skills enable you to provide Developer Lightspeed for Red Hat Developer
Hub (RHDH) with organization-specific instructions and reference material. For
example, you can add skills that describe your development standards,
troubleshooting procedures, or approved operational workflows.

Developer Lightspeed loads skills from the local file system when the
Lightspeed Core Service (LCORE) starts. To make skills available, mount the
skills into the `lightspeed-core` container and configure their location in the
`lightspeed-stack.yaml` file.

## About Agent Skills

Each skill is stored in its own directory. The directory must contain a
`SKILL.md` file with the skill name, description, and instructions. A skill can
also contain a `references` directory with supporting content.

For example:

```text
skills/
├── coding-standards/
│   ├── SKILL.md
│   └── references/
│       └── approved-libraries.md
└── openshift-troubleshooting/
    ├── SKILL.md
    └── references/
        └── common-errors.md
```

Skills provide instructions and reference content to the large language model
(LLM). They do not modify the model or provide executable tools.

## Configuring Agent Skills

### Prerequisites

* You have cluster administrator privileges.
* Developer Lightspeed for RHDH is configured, or you are preparing its
  configuration for a new installation.
* You have a skills directory in a Git repository or another storage location
  that your deployment can access.
* The skills directory contains one or more valid `SKILL.md` files.
* If an init container retrieves the skills from a Git repository, the cluster
  can access the repository and pull the init-container image.

### Procedure

1. In the custom `lightspeed-stack.yaml` file, add the mounted directory under
   `skills.paths`:

   ```yaml
   skills:
     paths:
       - /app-root/skills
   ```

   A path can identify either a single skill directory or a parent directory
   that contains multiple skill directories.

2. Ensure that the custom `lightspeed-stack.yaml` file is mounted in the
   `lightspeed-core` container.

   For an Operator installation, reference the ConfigMap that contains the
   file in the Backstage custom resource:

   ```yaml
   apiVersion: rhdh.redhat.com/v1alpha5
   kind: Backstage
   metadata:
     name: <rhdh_instance_name>
   spec:
     application:
       extraFiles:
         configMaps:
           - name: <lightspeed_stack_config_map>
             key: lightspeed-stack.yaml
             mountPath: /app-root
             containers:
               - lightspeed-core
   ```

   For an RHDH 2.1 Helm installation, reference your custom ConfigMap in the
   `values.yaml` file:

   ```yaml
   intelligentAssistant:
     enabled: true
     config:
       stack:
         existingConfigMap:
           name: <lightspeed_stack_config_map>
           key: lightspeed-stack.yaml
   ```

3. Make the skills directory available to the `lightspeed-core` container.

   If you already mount a volume containing your skills into the
   `lightspeed-core` container, you can skip the init-container configuration.
   Mount the existing volume at `/app-root/skills`, or update `skills.paths` to
   match its mount path.

   Otherwise, configure the volume, init container, and mount before you
   deploy or upgrade RHDH. This ensures that the skills are present when LCORE
   starts.

   For an Operator installation, add a strategic merge patch to the Backstage
   custom resource:

   ```yaml
   apiVersion: rhdh.redhat.com/v1alpha5
   kind: Backstage
   metadata:
     name: <rhdh_instance_name>
   spec:
     deployment:
       patch:
         spec:
           template:
             spec:
               volumes:
                 - name: lightspeed-skills
                   emptyDir: {}
               initContainers:
                 - name: fetch-lightspeed-skills
                   image: <image_with_git_client>
                   imagePullPolicy: IfNotPresent
                   command:
                     - /bin/sh
                     - -ec
                   args:
                     - |
                       git clone --depth 1 --branch <repository_ref> \
                         <skills_repository_url> /work/.source
                       test -d /work/.source/skills
                       cp -R /work/.source/skills/. /work/
                       rm -rf /work/.source
                   volumeMounts:
                     - name: lightspeed-skills
                       mountPath: /work
               containers:
                 - name: lightspeed-core
                   volumeMounts:
                     - name: lightspeed-skills
                       mountPath: /app-root/skills
                       readOnly: true
   ```

   For an RHDH 2.1 Helm installation, add the following configuration to the
   `values.yaml` file. The chart appends these entries to the generated pod
   specification:

   ```yaml
   intelligentAssistant:
     enabled: true
     core:
       extraVolumeMounts:
         - name: lightspeed-skills
           mountPath: /app-root/skills
           readOnly: true

   extraVolumes:
     - name: lightspeed-skills
       emptyDir: {}

   extraInitContainers:
     - name: fetch-lightspeed-skills
       image: <image_with_git_client>
       imagePullPolicy: IfNotPresent
       command:
         - /bin/sh
         - -ec
       args:
         - |
           git clone --depth 1 --branch <repository_ref> \
             <skills_repository_url> /work/.source
           test -d /work/.source/skills
           cp -R /work/.source/skills/. /work/
           rm -rf /work/.source
       volumeMounts:
         - name: lightspeed-skills
           mountPath: /work
   ```

   Replace the following values:

   * `<image_with_git_client>`: An approved image that contains a POSIX shell
     and Git.
   * `<skills_repository_url>`: The URL of the repository that contains the
     skills.
   * `<repository_ref>`: The branch or tag to retrieve.

4. Optional: Grant a team permission to view skills information by adding the
   `intelligent-assistant.skills` permission to your RBAC policy:

   ```csv
   p, role:default/<team>, intelligent-assistant.skills, use, allow
   ```

   The `intelligent-assistant.skills` permission controls visibility only. It
   does not control whether LCORE loads skills or whether configured skills
   influence answers. Users who do not have this permission still benefit from
   the configured skills when they use Developer Lightspeed. Because users can
   ask the LLM to list the available skills, do not use this permission as a
   security boundary for confidential skill names or descriptions.

5. Apply the Backstage custom resource or install or upgrade the Helm release.

   Define the configuration before the RHDH Deployment is created. When you
   update an existing installation, ensure that the change creates a new RHDH
   pod. LCORE reads the mounted skills only during startup and does not reload
   changed skill files while the pod is running.

### Verification

1. Verify that the RHDH pod is ready:

   ```bash
   oc get pods -l app.kubernetes.io/instance=<rhdh_instance_name>
   ```

2. Verify that the skill files are mounted in the `lightspeed-core` container:

   ```bash
   oc exec <rhdh_pod_name> -c lightspeed-core -- \
     find /app-root/skills -name SKILL.md -print
   ```

3. Open Developer Lightspeed and send the following query:

   ```text
   List available skills.
   ```

   Verify that the LLM responds with the skills that are available in the
   current deployment.

4. Ask a question that is covered by one of the configured skills and verify
   that the response follows the skill instructions.

### Alternative: Use a ConfigMap in a disconnected environment

If the RHDH cluster cannot access a skills repository, store each file used by
the skills in a ConfigMap. Give every file a unique ConfigMap key, including
files in `references` or other supporting directories:

```bash
oc create configmap <skills_config_map> \
  --from-file=coding-standards-SKILL.md=skills/coding-standards/SKILL.md \
  --from-file=coding-standards-approved-libraries.md=skills/coding-standards/references/approved-libraries.md \
  --from-file=coding-standards-example-policy.yaml=skills/coding-standards/examples/example-policy.yaml
```

List every file explicitly. The `oc create configmap --from-file=<directory>`
command does not recursively include subdirectories.

Mount the ConfigMap instead of configuring an init container. For a Helm
installation, use the following `values.yaml` configuration:

```yaml
intelligentAssistant:
  enabled: true
  core:
    extraVolumeMounts:
      - name: lightspeed-skills
        mountPath: /app-root/skills
        readOnly: true

extraVolumes:
  - name: lightspeed-skills
    configMap:
      name: <skills_config_map>
      items:
        - key: coding-standards-SKILL.md
          path: coding-standards/SKILL.md
        - key: coding-standards-approved-libraries.md
          path: coding-standards/references/approved-libraries.md
        - key: coding-standards-example-policy.yaml
          path: coding-standards/examples/example-policy.yaml
```

For an Operator installation, add the ConfigMap volume and the
`lightspeed-core` volume mount to the Backstage custom resource. Do not add an
init container:

```yaml
apiVersion: rhdh.redhat.com/v1alpha5
kind: Backstage
metadata:
  name: <rhdh_instance_name>
spec:
  deployment:
    patch:
      spec:
        template:
          spec:
            volumes:
              - name: lightspeed-skills
                configMap:
                  name: <skills_config_map>
                  items:
                    - key: coding-standards-SKILL.md
                      path: coding-standards/SKILL.md
                    - key: coding-standards-approved-libraries.md
                      path: coding-standards/references/approved-libraries.md
                    - key: coding-standards-example-policy.yaml
                      path: coding-standards/examples/example-policy.yaml
            containers:
              - name: lightspeed-core
                volumeMounts:
                  - name: lightspeed-skills
                    mountPath: /app-root/skills
                    readOnly: true
```

The ConfigMap size limit applies to the combined skills content. After mounting
the ConfigMap, configure `/app-root/skills` under `skills.paths` as described in
the main procedure.

## Updating skills

To add or update skills, update the source repository, ConfigMap, or storage
volume and create a new RHDH pod. For an init-container deployment, a pod
restart retrieves the configured repository reference again. LCORE does not
detect skill changes in a running pod.

Pin the skills source to a reviewed branch, tag, or commit that follows your
organization's change-management policy. In disconnected environments, use the
ConfigMap alternative. If you use an init container instead, mirror its image
and make the skills content available from a source that the cluster can
access.

## Limitations

* The Developer Lightspeed user interface does not currently provide a view
  that lists the available skills. Users can ask the LLM to `List available
  skills`, and the LLM can respond with the skills available to the deployment.
* Skills are loaded when LCORE starts. Adding or modifying skill files requires
  a new RHDH pod.
* Skills must be available on the local file system of the `lightspeed-core`
  container. LCORE does not retrieve skills directly from a remote URL.
* Skills provide instructions and reference content only. Executable
  capabilities must be provided separately, for example through Model Context
  Protocol (MCP) tools.
* Skill names must be unique across all configured paths.

## Source material for documentation review

The following engineering sources informed this draft:

* [RHIDP-14221: Skills support backend epic](https://redhat.atlassian.net/browse/RHIDP-14221)
* [RHIDP-14224: LCORE deployment configuration](https://redhat.atlassian.net/browse/RHIDP-14224)
* [RHIDP-14225: RBAC permission](https://redhat.atlassian.net/browse/RHIDP-14225)
* [RHIDP-14227: Documentation](https://redhat.atlassian.net/browse/RHIDP-14227)
* [RHIDP-16676: Development-cluster skills deployment](https://redhat.atlassian.net/browse/RHIDP-16676)
* [lightspeed-configs PR 52](https://github.com/redhat-ai-dev/lightspeed-configs/pull/52)
* [rhdh-plugins PR 4204](https://github.com/redhat-developer/rhdh-plugins/pull/4204)
* [ai-rolling-demo-gitops PR 351](https://github.com/redhat-ai-dev/ai-rolling-demo-gitops/pull/351)
* [RHDH Helm chart 2.1 values](https://github.com/redhat-developer/rhdh-chart/blob/redhat-developer-hub-2.1.0/charts/rhdh/values.yaml)
* [Configure Developer Lightspeed for RHDH](https://docs.redhat.com/en/documentation/red_hat_developer_hub/1.10/html/interacting_with_red_hat_developer_lightspeed_for_red_hat_developer_hub/configure-to-initialize-the-ai-assistant_interacting-with-developer-lightspeed-for-rhdh)
* [Configure RHDH deployment by using the Operator](https://docs.redhat.com/en/documentation/red_hat_developer_hub/1.10/html/configuring_red_hat_developer_hub/configure-rhdh-deployment-when-using-the-operator_configuring-rhdh)
* [Configure Developer Lightspeed for RHDH](https://docs.redhat.com/en/documentation/red_hat_developer_hub/1.10/html/interacting_with_red_hat_developer_lightspeed_for_red_hat_developer_hub/configure-to-initialize-the-ai-assistant_interacting-with-developer-lightspeed-for-rhdh)
* [Customize Developer Lightspeed AI responses](https://docs.redhat.com/en/documentation/red_hat_developer_hub/1.10/html/interacting_with_red_hat_developer_lightspeed_for_red_hat_developer_hub/customize-ai-responses_configure-to-initialize-the-ai-assistant)
