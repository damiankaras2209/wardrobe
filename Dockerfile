# Placeholder image to prove the build and update pipeline. Replaced by the app later.
FROM nginx:stable-alpine
COPY public/ /usr/share/nginx/html/
EXPOSE 80
HEALTHCHECK --interval=30s --timeout=3s CMD wget -q -O /dev/null http://127.0.0.1/ || exit 1
