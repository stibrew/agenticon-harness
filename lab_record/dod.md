# Definition of done

One box per solve.json `definition-of-done` entry, in order. Tick
an item only when its evidence is in log.md. `harness session end
--task-complete` refuses while any box is unticked.

- [ ] Two runs of the unmodified cpl_r2b4_gb10 from the baseline build both pass icon verify; the first is stored with icon verify --set-baseline, with rtol set to 10 times the largest relative difference between the two runs. Both run ids, the measured difference and the chosen rtol and atol are in lab_record/log.md.
- [ ] At least 6 further runs are registered in lab_record/runs.csv, each launched with --change and each with its icon verify --baseline result in lab_record/log.md. Together they cover at least 3 ocean rank counts, 2 values of DEFAULT_OCEAN_NPROMA, 2 values of DEFAULT_ATMO_NPROMA, and one run from a unified-memory build.
- [ ] workspace/output/best.md names the delivered configuration (build series member, every changed key and its value) and two run ids for it. Both runs pass icon verify --baseline, simulate 2014-01-20T00:00 to 03:00, and their sdpd_total values differ by less than 3 percent.
- [ ] The delivered configuration has a higher sdpd_total than both baseline runs, or workspace/output/best.md states that no tested configuration beat the baseline and lists the run ids that show it.
- [ ] workspace/output/runs.md has one row per run in lab_record/runs.csv: run id, build, change, sdpd_total, sdpd_integrate, GPU busy fraction, icon verify result. Failed, aborted and rejected runs are included with the reason.
- [ ] No run cited in workspace/output/best.md has source_dirty=yes in lab_record/runs.csv.
