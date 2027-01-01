from hypothesis import settings

# The same profiles as loop/tests/conftest.py, so that tests/ also runs on its
# own. The gate generates the same cases on each run. Run "explore" by hand to
# search further: uv run pytest --hypothesis-profile=explore tests/
settings.register_profile(
    "gate", derandomize=True, max_examples=200, deadline=None, database=None
)
settings.register_profile("explore", max_examples=5000, deadline=None)
settings.load_profile("gate")
