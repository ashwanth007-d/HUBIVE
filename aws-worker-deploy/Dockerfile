FROM public.ecr.aws/lambda/python:3.12

# Install system dependencies (tar, xz for unpacking, fontconfig and DejaVu fonts for subtitle rendering)
RUN dnf install -y tar xz fontconfig dejavu-sans-fonts dejavu-serif-fonts && dnf clean all

# Determine architecture and download appropriate static ffmpeg build
RUN ARCH=$(uname -m) && \
    if [ "$ARCH" = "x86_64" ]; then \
      FFMPEG_URL="https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"; \
    elif [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then \
      FFMPEG_URL="https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-arm64-static.tar.xz"; \
    else \
      echo "Unknown architecture: $ARCH" && exit 1; \
    fi && \
    echo "Downloading ffmpeg from $FFMPEG_URL for architecture $ARCH" && \
    curl -L "$FFMPEG_URL" -o ffmpeg.tar.xz && \
    tar -xf ffmpeg.tar.xz && \
    mv ffmpeg-*-static/ffmpeg /usr/bin/ffmpeg && \
    mv ffmpeg-*-static/ffprobe /usr/bin/ffprobe && \
    rm -rf ffmpeg.tar.xz ffmpeg-*-static

# Copy requirements.txt
COPY requirements.txt ${LAMBDA_TASK_ROOT}

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code and folders
COPY *.py templates.json ${LAMBDA_TASK_ROOT}/
COPY engines/ ${LAMBDA_TASK_ROOT}/engines/
COPY audio_sample/ ${LAMBDA_TASK_ROOT}/audio_sample/
COPY aws-worker-deploy/lambda_handler.py ${LAMBDA_TASK_ROOT}/

# Set the CMD to the handler
CMD [ "lambda_handler.handler" ]
