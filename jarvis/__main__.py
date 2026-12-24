import sys


def text_session() -> None:
    from dotenv import load_dotenv

    from jarvis.agent.chat import ConversationAgent
    from jarvis.host.executor import HostContext
    from jarvis.paths import PROJECT_ROOT

    load_dotenv(PROJECT_ROOT / ".env")
    agent = ConversationAgent(HostContext())
    for line in sys.stdin:
        if line.strip() == "/exit":
            return
        if line.strip():
            print(agent.handle_user_text(line).reply, flush=True)

if __name__ == "__main__":
    if sys.argv[1:] == ["--text"]:
        text_session()
    else:
        from jarvis.app import main

        main()
