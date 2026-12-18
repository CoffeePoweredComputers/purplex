# Sandbox image for secure code execution: Python, Java (OpenJDK 17) and C (gcc 12).
#
# The tag is versioned (CODE_EXECUTION["DOCKER_IMAGE"], default purplex/sandbox:2).
# Bump it whenever this file changes: production's docker-in-docker daemon keeps
# an image under an existing tag and never rebuilds it on its own.
# Build it with `python manage.py build_sandbox_image`.
#
# Pinned to Debian 12 (bookworm): it ships OpenJDK 17, which the Java timing
# budget was measured against. Plain python:3.11-slim now follows Debian 13.
FROM python:3.11-slim-bookworm

# Create non-root user for execution
RUN useradd -m -u 1000 -s /bin/bash sandbox && \
    mkdir -p /sandbox /tmp/execution && \
    chown -R sandbox:sandbox /sandbox /tmp/execution

# Install only essential packages that students might need
# Intentionally minimal to reduce attack surface
RUN pip install --no-cache-dir numpy==1.24.3

# Java and C toolchains. jmods is only used by jlink, which the sandbox never
# runs, so it is dropped to keep the image smaller.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        openjdk-17-jdk-headless \
        gcc \
        libc6-dev && \
    rm -rf /usr/lib/jvm/java-17-openjdk-amd64/jmods \
           /var/lib/apt/lists/* /var/cache/apt/archives/*.deb

# Dynamic AppCDS archive for javac, built once here and read-only at runtime.
# It roughly halves compile time. The JVM only maps it when the options that
# shape the archive match, so the Java runner must start javac with exactly
# these -J flags, the same javac options (-proc:none -g:none -encoding UTF-8)
# and -J-XX:SharedArchiveFile=/opt/purplex/cds/javac.jsa. With -Xshare:auto a
# mismatch is not an error; javac just runs without the archive, more slowly.
ARG JAVAC_JVM_FLAGS="-J-Xmx96m -J-XX:+UseSerialGC -J-XX:TieredStopAtLevel=1 -J-XX:CICompilerCount=1 -J-Xshare:auto -J-XX:-UsePerfData -J-XX:ReservedCodeCacheSize=16m"
COPY cds-training/ /tmp/cds-training/
RUN mkdir -p /opt/purplex/cds && \
    javac ${JAVAC_JVM_FLAGS} \
        -J-XX:ArchiveClassesAtExit=/opt/purplex/cds/javac.jsa \
        -proc:none -g:none -encoding UTF-8 -d /tmp/cds-training/out \
        /tmp/cds-training/Solution.java /tmp/cds-training/Main.java && \
    test -s /opt/purplex/cds/javac.jsa && \
    chmod 0444 /opt/purplex/cds/javac.jsa && \
    chmod 0755 /opt/purplex /opt/purplex/cds && \
    rm -rf /tmp/cds-training

# Set up security restrictions
RUN chmod 755 /sandbox && \
    chmod 1777 /tmp

# Set working directory
WORKDIR /sandbox

# Switch to non-root user
USER sandbox

# Set Python to run in isolated mode
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONNOUSERSITE=1 \
    PYTHONPATH=/sandbox

# Default command (will be overridden)
CMD ["python", "-c", "print('Sandbox ready')"]
