# Built with the repository as context; Dockerfile.dockerignore limits what is sent.
FROM python:3.13-slim
RUN apt-get update -qq && apt-get install -y -qq wrk gcc >/dev/null
WORKDIR /benchmarks
COPY benchmarks/requirements.txt .
RUN pip install -q --no-cache-dir -r requirements.txt
COPY pyproject.toml README.md LICENSE /patera/
COPY src /patera/src
COPY packages/patera-database /patera/packages/patera-database
RUN pip install -q --no-cache-dir /patera /patera/packages/patera-database
COPY benchmarks/run.py .
COPY benchmarks/apps apps
ENTRYPOINT ["python", "run.py"]
