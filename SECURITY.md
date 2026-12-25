# Security and data handling

Report a suspected issue directly to the repository owner through an existing private channel. Include a minimal synthetic reproduction, affected revision and impact. Omit credentials and identifying details. Keep it out of public issues and logs.

- Run the dashboard on a trusted local machine. Any local user who can reach the listener can use it. Do not expose or tunnel its port. For service integration follow the [authenticated API runbook](docs/operations.md).
- Treat plugin packages, build hooks, native inference binaries and model files as executable or otherwise trusted inputs. Inspect their origin and pin versions. Never let a request choose a package, server or file path.
- Keep load tests on isolated, authorized fixtures. The local lab can still affect an external system if its loopback address is forwarded or proxies requests. Confirm the destination, workload and limits first.
- Treat supplied notes and model output as untrusted data. Do not paste secrets into a prompt. Review all generated experiments and all exports. Keep private inputs and results outside version control.
- Revoke exposed credentials immediately and notify the owner. Follow up with a repository history and artifact review. Never rewrite shared history without owner approval.
