"""Development helper: fetch and save inputs of many shards in parallel (used for the photosphere locus)."""
import json, sys, time
from concurrent.futures import ThreadPoolExecutor
import fetch

def one(key):
    if fetch.have_inputs("dev_cache", key):
        return key, "cached"
    for attempt in range(3):
        try:
            t = time.time()
            tables, info = fetch.fetch_shard(key)
            fetch.save_inputs("dev_cache", key, tables)
            info["wall_s"] = round(time.time() - t, 1)
            return key, info
        except Exception as e:  # noqa
            err = str(e)[:200]
            time.sleep(30)
    return key, "FAILED " + err

keys = sys.argv[1:]
with ThreadPoolExecutor(3) as ex, open("dev_cache/fetch_log.jsonl", "a") as log:
    for k, info in ex.map(one, keys):
        log.write(json.dumps({"key": k, "info": info}) + "\n"); log.flush()
        print(k, info if isinstance(info, str) else info.get("rows"), flush=True)
