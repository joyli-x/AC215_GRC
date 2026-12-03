FROM nginx:1.27-alpine
# nginx's entrypoint renders /etc/nginx/templates/*.template into conf.d, filling in env vars.
ENV API_UPSTREAM=http://api-service:8000
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY . /usr/share/nginx/html
EXPOSE 3000
