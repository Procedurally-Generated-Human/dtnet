"""reconvert_logs.py RUN_DIR... — rebuild clean/ from raw/ in finished run folders (tc, tcp, paths, iperf,
gaming, video), e.g. after a converter fix:  ./run.sh --data DIR python3 -B reconvert_logs.py /data/network_data/<run> ...
A folder in the layout from before setup/ existed is moved into the current one first (migrate_run_folder.py)."""
import sys
import helpers
import layout
import migrate_run_folder

for run in sys.argv[1:]:
    print("reconvert", run)
    if layout.is_old_layout(run):
        migrate_run_folder.migrate(run)
    p = layout.run_paths(run)
    helpers.convert_all_logs(raw_dir=p["interfaces_raw"], clean_dir=p["interfaces_clean"],
                             aqm_assignment_file=p["queue_disciplines"])
    helpers.convert_all_tcp_logs(tcp_dir=p["transport_raw"], tcp_clean_dir=p["transport_clean"])
    helpers.convert_all_path_logs(path_dir=p["paths_raw"], path_clean_dir=p["paths_clean"])
    helpers.convert_all_iperf_client_logs(traffic_dir=p["bulk_raw"], traffic_clean_dir=p["bulk_clean"])
    helpers.convert_all_gaming_logs(gaming_dir=p["gaming_raw"], gaming_clean_dir=p["gaming_clean"])
    helpers.convert_all_video_logs(video_dir=p["video_raw"], video_clean_dir=p["video_clean"])
