FROM python:3.12-slim
WORKDIR /app
COPY server/agent_api.py /app/agent_api.py
RUN mkdir -p /var/www/elanbot_data
EXPOSE 8100
CMD ["python3", "agent_api.py"]