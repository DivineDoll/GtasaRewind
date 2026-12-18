#!/bin/sh
cd ~/GtasaRewind || exit 1
git add -A
git commit -m "${1:-build}"
git push || exit 1
sleep 8
ID=$(gh run list -w "Android port" -L 1 --json databaseId -q '.[0].databaseId')
gh run watch "$ID" --exit-status \
  && gh run download "$ID" -D ~/storage/downloads/gtasa \
  || gh run view "$ID" --log-failed | tail -40
