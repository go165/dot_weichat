FROM python:3.12-slim
WORKDIR /app
COPY server.py agent.py ./
COPY web ./web
RUN mkdir /app/data && chown -R 10001:10001 /app/data
USER 10001:10001
ENV CHAT_BIND=0.0.0.0 CHAT_PORT=8080 CHAT_DATA=/app/data
EXPOSE 8080
CMD ["python3","server.py"]

