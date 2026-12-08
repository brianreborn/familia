# mailwake (#888)
central_waiter.py: central crew mail waiter. Live = hb file "pid epoch", pid exists, epoch < 90 s.
Seen only after 2xx post; state persisted in state.json; 30 min minimum per bot; unseen mail retried.
bot_waiter.py: per-bot waiter; writes "pid epoch" heartbeat. Test: python3 -m unittest scripts/mailwake/tests/test_central_waiter.py
Restart: write the key to <DIR>/key (umask 077); the process reads and deletes it. hb dir mode 1770.
