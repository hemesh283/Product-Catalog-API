FROM httpd:2.4.71-alpine

COPY apache/catalog.conf /usr/local/apache2/conf/extra/catalog.conf
RUN echo "Include conf/extra/catalog.conf" >> /usr/local/apache2/conf/httpd.conf
COPY frontend/ /usr/local/apache2/htdocs/