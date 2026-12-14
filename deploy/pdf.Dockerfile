FROM python:3.12-slim-trixie
# A separate offline renderer. No application, database, credentials or uploads.
RUN sed -i 's|http://deb.debian.org/|https://deb.debian.org/|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o APT::Update::Error-Mode=any -o Acquire::Retries=3 update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       texlive-latex-extra texlive-fonts-recommended texlive-plain-generic lmodern \
    && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:00d6bb959cfb3937e8df76a51b2f5b1d3586ccf14ffa6dd15a3cf25ecaf9ee60 https://raw.githubusercontent.com/AASJournals/AASTeX7/a22d7494854b19aa1141fa9d35a896e7e1f5a6a8/aastex701.cls /usr/local/share/texmf/tex/latex/aastex/aastex701.cls
RUN chmod 644 /usr/local/share/texmf/tex/latex/aastex/aastex701.cls && mktexlsr && kpsewhich aastex701.cls \
    && mkdir /renderer && chown 10001:10001 /renderer
COPY deploy/pdf_worker.py /worker.py
USER 10001:10001
ENV HOME=/tmp
CMD ["python", "-I", "-B", "/worker.py"]
