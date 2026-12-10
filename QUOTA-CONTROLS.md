# Central YouTube catalog quota controls

Both scanners are manual-only pending explicit approval. The duplicate scanner in booltv-plus is retired. Installed APKs continue reading the existing ofek-catalog release.

* Kids: max 2,900 conservative estimated units and 3 search calls (existing code); approved sources first; separate discovery-only option does not query YouTube. Existing state cache preserved.
* VOD: max 2,500 conservative estimated units and 12 search calls; known sources first; optional discovery defaults off.
* Combined maximum for these two reserved attempts: 5,400 conservative estimated units and 15 searches per Pacific quota day. Actual Google project limits and other clients must be checked independently.
* Both workflows share one concurrency group. A lightweight Git tag reserves one API attempt per scanner per Pacific day before API calls; a failed reservation stops the job. Tags contain no keys or catalog data. Do not delete reservation tags or rerun historical workflow revisions to circumvent limits.
* Failed/empty refreshes retain last published catalog. Kids stops publication on global API errors. Secret remains repository Actions secret YT_API_KEY; never commit or print it.
* No automatic schedule is enabled until explicit approval. Restore daily scheduling only after quota verification and successful controlled publication.
