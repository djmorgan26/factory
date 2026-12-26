FROM python:3.13-slim
# Not needed to run the app, and the packages inside it have had known vulnerabilities.
RUN python -m pip uninstall --yes --root-user-action ignore pip
WORKDIR /app
COPY shop shop
COPY data data
USER 65532:65532
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
CMD ["python", "-m", "shop.api"]
