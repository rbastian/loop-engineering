import signal

from hypothesis import settings

# A shell starts a background job with SIGINT ignored, and child processes
# inherit that. bash cannot trap a signal that was ignored at its start, so
# run.sh would not stop on the watchdog or Ctrl+C. A handled signal goes back
# to its default after exec, so this gives run.sh a normal SIGINT (lpe-rci).
signal.signal(signal.SIGINT, signal.default_int_handler)

# The gate generates the same cases on each run. Run "explore" by hand to
# search further: uv run pytest --hypothesis-profile=explore
# loop/tests/test_properties.py
settings.register_profile(
    "gate", derandomize=True, max_examples=200, deadline=None, database=None
)
settings.register_profile("explore", max_examples=5000, deadline=None)
settings.load_profile("gate")
