# Paperless chat hard-question test

Runs Paperless-ngx (latest) + Redis + llama.cpp serving MiniCPM5-2B Q8_0,
imports the Roche cobas HCV 6800/8800 package insert, and asks 10 hard
questions through the native chat API. Results land in results.md.

Usage on a Docker host:
  git clone https://github.com/vkt1414/paperless-chat-test.git
  cd paperless-chat-test && ./run.sh

Paperless binds 127.0.0.1:8879 only. Admin password is generated into .env.
