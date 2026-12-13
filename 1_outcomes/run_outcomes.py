#!/usr/bin/env python3
"""
NavCity outcomes: rawdata -> per-target and per-block tables.

    python run_outcomes.py               # outcomes tables only
    python run_outcomes.py --plots       # also trajectory files and maps (slow)

    python run_outcomes.py --with-excluded   # also the excluded people, as a separate group:
                                             # <input>/_excluded -> <output>/_excluded, same files

    # the same by hand (any input/output folders):
    python run_outcomes.py --input-dir  03_data/rawdata/navcity/_excluded \
                           --output-dir 03_data/derivatives/navcity/_excluded

Reads   --input-dir   (default 03_data/rawdata/navcity/): sub-*/*_ses-beh_task-navcity_block-{1,2,3}.csv
                      The default holds the people used for NavCity (build_rawdata.py sorts
                      excluded people into rawdata/navcity/_excluded/, which is not read).
        02_participants/built_participants.tsv        (age group)
Writes  --output-dir  (default 03_data/derivatives/navcity/; see README for every file)
        Everyone read from --input-dir is processed and written the same way: who is in an
        analysis is decided by which rawdata folder is read, not here.

Relative --input-dir / --output-dir are taken from the nav_study folder (--study-root).
"""

import argparse
import glob
import os
import re
import shutil
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from metrics import (TARGETS, calculate_all_metrics, load_block,  # noqa: E402
                     missing_positions, summarise_blocks)

STUDY_ROOT = Path(__file__).resolve().parents[3]   # .../nav_study
SESSION = 'ses-beh'
BLOCKS = (1, 2, 3)
AGE_GROUPS = {'YA': ('ya', 'Young'), 'OA': ('oa', 'Older')}


# ------------------------------------------------------------------ inputs
def read_participants(study: Path) -> pd.DataFrame:
    p = pd.read_csv(study / '02_participants' / 'built_participants.tsv', sep='\t', dtype=str)
    return p.set_index('participant_id')


def find_blocks(input_dir: Path) -> dict:
    """{participant_id: {block: path}} for the NavCity block files in input_dir/sub-*/.
    Subfolders such as _excluded/ are not read (only sub-* folders directly in input_dir)."""
    out = {}
    for f in glob.glob(str(Path(input_dir) / 'sub-*' / f'sub-*_{SESSION}_task-navcity_block-*.csv')):
        m = re.search(r'sub-([A-Z]+\d+)_.*_block-(\d)\.csv$', f)
        out.setdefault(m.group(1), {})[int(m.group(2))] = f
    return out


# ------------------------------------------------------------------ outputs
def write_csv(df: pd.DataFrame, path: Path, index_col: bool = True) -> None:
    """
    index_col=True writes a leading unnamed 0..n-1 column, as the paper's
    files had: the figure/stats Rmds drop it with select(-1).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    df.reset_index(drop=True).to_csv(path, index=index_col, na_rep='NA')
    print(f'Wrote {path.relative_to(path.parents[2])}  ({len(df)} rows)')


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--study-root', type=Path, default=STUDY_ROOT)
    ap.add_argument('--input-dir', type=Path, default=None,
                    help='rawdata NavCity folder to read (default: <study-root>/03_data/rawdata/navcity)')
    ap.add_argument('--output-dir', type=Path, default=None,
                    help='default: <study-root>/03_data/derivatives/navcity')
    ap.add_argument('--plots', action='store_true',
                    help='also write per-target trajectory files and maps')
    ap.add_argument('--with-excluded', action='store_true',
                    help='after the main run, run <input>/_excluded as a separate group into <output>/_excluded')
    args = ap.parse_args()

    study = args.study_root
    rel = lambda p: p if p.is_absolute() else study / p
    inp = rel(args.input_dir) if args.input_dir else study / '03_data' / 'rawdata' / 'navcity'
    out = rel(args.output_dir) if args.output_dir else study / '03_data' / 'derivatives' / 'navcity'
    if not inp.is_dir():
        sys.exit(f'--input-dir not found: {inp}')
    print(f'Reading {inp}\nWriting {out}')

    participants = read_participants(study)
    blocks = find_blocks(inp)
    rows, skipped, loaded, missing = [], [], {}, []
    for pid in sorted(blocks):
        have = blocks[pid]
        if sorted(have) != list(BLOCKS):
            skipped.append((pid, f'blocks present: {sorted(have)}'))
            continue
        for b in BLOCKS:
            data = load_block(have[b])
            if args.plots:
                loaded[(pid, b)] = data
            res = calculate_all_metrics(data).reset_index()
            mp = missing_positions(data)
            if len(mp):
                mp.insert(0, 'Participant', pid)
                mp.insert(1, 'Block_Num', b)
                missing.append(mp)
            if len(res) != len(TARGETS):
                print(f'Note: {pid} block {b} has {len(res)} of {len(TARGETS)} targets')
            res.insert(0, 'Participant', pid)
            res.insert(1, 'Block_Num', b)
            rows.append(res)
        print(f'{pid}: done')

    if not rows:
        sys.exit(f'No participant in {inp} has all {len(BLOCKS)} NavCity blocks; nothing written. '
                 f'Skipped: {", ".join(f"{p} ({w})" for p, w in skipped) or "none"}')
    by_target = pd.concat(rows, ignore_index=True)
    info = participants.reindex(by_target['Participant'])
    done = set(by_target['Participant'])

    # Per participant, per block (same files as the original pipeline wrote). A per_participant
    # folder of someone no longer in --input-dir (e.g. excluded since the last run) is removed.
    for (pid, b), df in by_target.groupby(['Participant', 'Block_Num']):
        p = out / 'per_participant' / pid / f'b{b}_results.csv'
        p.parent.mkdir(parents=True, exist_ok=True)
        df.drop(columns=['Participant', 'Block_Num']).to_csv(p, index=False, na_rep='NA')
    pp = out / 'per_participant'
    for stale in sorted(d for d in pp.iterdir() if d.is_dir() and d.name not in done):
        try:
            shutil.rmtree(stale)
            print(f'Removed {stale.name} from {pp} (not in {inp} any more)')
        except OSError as e:
            print(f'WARNING: could not remove {stale} ({e}); delete it by hand')

    # One table for everyone read, labelled with age group and inclusion status
    labelled = by_target.copy()
    labelled.insert(1, 'Age_Group', info['age_group'].values)
    labelled.insert(2, 'incl_navcity_nara', info['incl_navcity_nara'].values)
    write_csv(labelled, out / 'all_merged_results.csv', index_col=False)        # YA + OA

    # Split by age group
    for age, (prefix, _) in AGE_GROUPS.items():
        sel = by_target[(info['age_group'] == age).values]
        write_csv(sel, out / f'{prefix}_merged_results.csv')
        write_csv(summarise_blocks(sel, 'mean'), out / f'{prefix}_averaged_results.csv')
        write_csv(summarise_blocks(sel, 'sum'), out / f'{prefix}_summed_results.csv')

    not_one = sorted(p for p in done if participants.get('incl_navcity_nara', pd.Series(dtype=str)).get(p) != '1')
    # Targets where rawdata has NA positions (see editable_rawdata_corrections.xlsx set_na rows):
    # Orientation_Time and Total_Time are NA there
    log = pd.concat(missing, ignore_index=True) if missing else pd.DataFrame(
        columns=['Participant', 'Block_Num', 'Target_Name', 'rows_with_NA_position', 'seconds_with_NA_position'])
    log['outcomes_set_to_NA'] = 'Orientation_Time, Total_Time'
    log_path = out / 'targets_with_NA_positions.tsv'
    log.to_csv(log_path, sep='\t', index=False)
    print(f'Wrote {log_path.name} ({len(log)} targets)')
    old_log = out / 'corrections_applied.tsv'
    if old_log.exists():
        old_log.unlink()   # replaced by targets_with_NA_positions.tsv (2026-11-11)
    if skipped:
        print('Skipped (not all 3 blocks in rawdata):')
        for pid, why in skipped:
            print(f'  {pid}: {why}')
    if not_one:
        print(f'Note: processed people whose incl_navcity_nara is not 1 '
              f'(undecided, or an _excluded run): {", ".join(not_one)}')

    if args.plots:
        from visualization import extract_target_trajectories, plot_target_maps
        extract_target_trajectories(loaded, out)
        plot_target_maps(out)

    if args.with_excluded:
        ex_in, ex_out = inp / '_excluded', out / '_excluded'
        if not ex_in.is_dir():
            print(f'--with-excluded: no {ex_in}, nothing to run')
            return
        print(f'\n=== Excluded group (separate run): {ex_in} -> {ex_out}')
        import subprocess
        cmd = [sys.executable, __file__, '--study-root', str(study), '--input-dir', str(ex_in), '--output-dir', str(ex_out)]
        if args.plots:
            cmd.append('--plots')
        r = subprocess.run(cmd)
        if r.returncode:
            sys.exit(f'Excluded-group run failed (exit {r.returncode})')


if __name__ == '__main__':
    main()
