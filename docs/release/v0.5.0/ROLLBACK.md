# Reversible Pages rollback

Use the previous approved public static archive, `optimizer-workspace-v0.4.0.zip`, from the [v0.4.0 release](https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/releases/tag/v0.4.0). Its SHA-256 is `2567fc1f1a2f8d463f65f25db7d6062b83646dadbe15374fa42b943328093dc0`. The annotated tag peels to `9e79b5d1ac9f61f325ce24e2d823531c6bc6c344`.

1. Verify the downloaded archive, its independent site inventory and every expanded member. Compare the site tree and repository-level inventory with the v0.4.0 tag.
2. Prepare an ordinary forward commit that restores the v0.4.0 site, root inventory and matching README from the pinned public tree and removes only the superseded live site members. Preserve the stable release records, tags and GitHub release attachments.
3. Validate the commit. With approval, dispatch the existing Pages workflow from public `main` with that exact commit SHA.
4. Check deployment status, HTTP availability, site version, evidence, file digests and the restored deep links from the public URL. Record the rollback commit and deployment.
