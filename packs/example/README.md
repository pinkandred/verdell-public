# Example pack: a README and a unit-tested function

A small, neutral project that shows the whole loop: Verdell plans a job, two agent members do the work through the
coding agents you are signed in to, an independent validator checks the files, Verdell grades the real deliverables,
and you make the final call. A third member, Juno Reyes on Grok, is optional: it joins only if you are signed in
to Grok (see Routes in the top-level README).

```bash
mkdir -p ~/verdell-example && git -C ~/verdell-example init
verdell pack apply packs/example --job packs/example/jobs/slugify.json
```

`project.json` points the project at `~/verdell-example`; change `workspace` there to use another folder.

What `verdell pack apply packs/example` sets up, through Verdell's own services:

- the project "Slugify" (LAB and COLLECTIVE, Guided autonomy) on the folder named in `project.json`;
- the taste to grade against (`grading.md`) and its starter lessons;
- the locked reference in `references/`, as a Prime artifact;
- the Collective and Verdell's own routes (`members.json`);
- the Canon entries in `canon/`, always as **proposed**. Only your accept makes one Canon.

With `--job`, the job in `jobs/slugify.json` goes on the workbench and waits in Needs You for your START. Applying
again adds nothing twice and does not touch an entry you have already decided on.
