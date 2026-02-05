import os
from langchain_openai import ChatOpenAI
from langchain_classic.memory import ConversationSummaryMemory  # ✅ v1 需要从 classic 导入

def main():
    model_name = os.getenv("MODEL", "gpt-4o-mini")

    summarizer_llm = ChatOpenAI(model=model_name, temperature=0)
    chat_llm = ChatOpenAI(model=model_name, temperature=0.3)

    memory = ConversationSummaryMemory(llm=summarizer_llm)

    print("✅ ConversationSummaryMemory demo (LangChain v1 + langchain-classic)")
    print("输入 /exit 退出\n")

    while True:
        user_text = input("You: ").strip()
        if not user_text:
            continue
        if user_text.lower() == "/exit":
            break

        summary = memory.load_memory_variables({}).get("history", "")
        print(summary)
        prompt = (
            "你是一个简洁的助手，用中文回答。\n\n"
            f"【到目前为止的对话摘要】\n{summary}\n\n"
            f"【用户本轮问题】\n{user_text}\n"
        )

        resp = chat_llm.invoke(prompt)
        assistant_text = resp.content
        print(f"AI: {assistant_text}\n")

        memory.save_context({"input": user_text}, {"output": assistant_text})

if __name__ == "__main__":
    main()
