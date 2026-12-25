import signal

# A shell starts a background job with SIGINT ignored, and child processes
# inherit that. bash cannot trap a signal that was ignored at its start, so
# run.sh would not stop on the watchdog or Ctrl+C. A handled signal goes back
# to its default after exec, so this gives run.sh a normal SIGINT (lpe-rci).
signal.signal(signal.SIGINT, signal.default_int_handler)
