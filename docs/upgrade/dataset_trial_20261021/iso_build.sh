set -e
R=/mnt/d/src/qmt_gate/data/dataset_replica_20261021
ETF=/home/wjc/src/github/etf
S=$R/iso
BASE_DS=$ETF/etf_data_fetcher/data/r5_equity_20261005/ed07c46754966c7be841e968773e003bd51413bd3f8c3f11492832869a8145a4
DERIVED=/home/wjc/.devspace/worktrees/etf-66592e8a/artifacts/e3795_live_verification/baseline_repair/data/source_snapshots/r5_equity_20260924_derived_20261005
rm -rf $S; mkdir -p $S/data_root/source_snapshots $S/cfg
cp -r $BASE_DS $S/data_root/
cp -r $DERIVED $S/data_root/source_snapshots/
cp $ETF/research_inputs/current/provenance.yaml $S/cfg/provenance.yaml
sed "s#^  data_root: .*#  data_root: $S/data_root#; s#^  output_root: .*#  output_root: $S/artifacts#" $ETF/research_inputs/current/common.yaml > $S/cfg/common.yaml
grep -n "data_root\|output_root" $S/cfg/common.yaml
cd $ETF
timeout 1500 .venv/bin/python tools/r5_dataset_workflow.py update --config $S/cfg/common.yaml --source-snapshot $R/out/source_8002_pool31 --end-date 20260924 --output-data-root $S/out_data --work-root $S/work 2>&1 | tail -25
