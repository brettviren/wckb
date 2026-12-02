#!/bin/bash
uv tool install  --force -e \
    --with-executables-from datalad,git-annex,git-annex-remote-indico,git-annex-remote-docdb \
    '.[pdf,pptx,root,indico,docdb,llm,web]'

