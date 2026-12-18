#!/bin/sh
# Web-Fassungen des Felix-Films: 1280x720, 60 fps, ohne Ton. Aufruf: sh tools/film/encode_web.sh felix-intro-master.mp4
set -e
export SVT_LOG=1
src="$1"; out="$(dirname "$0")/../../app/static/video"
ffmpeg -hide_banner -v error -y -i "$src" -an -vf scale=1280:720:flags=lanczos -c:v libsvtav1 -crf 30 -preset 5 -pix_fmt yuv420p "$out/felix-intro.webm"
ffmpeg -hide_banner -v error -y -i "$src" -an -vf scale=1280:720:flags=lanczos -c:v libx264 -crf 21 -preset slow -pix_fmt yuv420p -movflags +faststart "$out/felix-intro.mp4"
ffmpeg -hide_banner -v error -y -ss 1.6 -i "$src" -frames:v 1 -vf scale=1280:720:flags=lanczos -q:v 4 "$out/felix-intro.jpg"
ls -l "$out"
