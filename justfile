# Set the compose environment to run against `development` (uses `.env`)
# or `test` (overrides `.env` with `.env.test`)

# Examples:
#     just dc up # uses the default "development" environment
#     just env=test dc up # uses the "test" environment

env := "development"
env_files := (
    if env == "development" { "--env-file .env" }
    else if env == "test" { "--env-file .env --env-file .env.test" }
    else { error("env must be either `development` or `test`") }
)

# Pass all arguments given to `just` unchanged and quoted using `$@`
set positional-arguments := true

# Print this output and exit
default:
    @just --list

# Run `docker compose` on the selected stack
dc *args:
    docker compose {{ env_files }} "$@"

# Run django's `manage.py` on the selected stack
dj command *args:
    docker compose {{ env_files }} run --rm app python3 manage.py "$@"

# Run tests on the test stack, e.g. `just test qfieldcloud.core.tests.test_permission`
test *args:
    just env=test dj test --keepdb -v2 "$@"

# Compile Django's `.in` into `.txt` (only `docker-compose.override.local.yml`)
uvcompile:
    docker compose run --rm uvcompile

# Compile Django's `.in` into `.txt` and upgrade indirect dependencies (only `docker-compose.override.local.yml`)
uvcompile-upgrade:
    docker compose run --rm uvcompile bash -c \
    'for f in *.in; do uv pip compile --no-strip-extras -q --upgrade -o "${f%.in}.txt" "$f"; done'
