module.exports = {
  apps: [
    {
      name: "charter-parser",
      script: "./venv/bin/uvicorn",
      args: "main:app --host 127.0.0.1 --port 8000 --workers 1",
      interpreter: "none",
      instances: 1,
      exec_mode: "fork",
      autorestart: true,
      watch: false,
      max_memory_restart: "150M",
      env: {
        PYTHONUNBUFFERED: "1"
      },
      out_file: "./logs/out.log",
      error_file: "./logs/err.log",
      merge_logs: true,
      time: true
    }
  ]
};
