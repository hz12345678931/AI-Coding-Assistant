"""模拟逐批生成报表，可在编辑器里观察实时输出并点击「停止运行」。"""

from time import sleep


def main() -> None:
    batch_count = 10
    print(f"开始生成报表，共 {batch_count} 批记录，每批约 2 秒。", flush=True)

    for batch in range(1, batch_count + 1):
        sleep(2)
        percent = batch * 100 // batch_count
        print(f"已处理 {batch}/{batch_count} 批（{percent}%）", flush=True)

    print("报表模拟完成，所有批次均已处理。", flush=True)


if __name__ == "__main__":
    main()
