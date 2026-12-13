"""scenario —— 把第 1 章那个故事跑成一条连续的业务流。

`labs/` 是十个互不相干的演示件，每个只为讲清一章的一节；`minichain/` 把六个技术 Lab
接成一条链。这个包做第三件事：**把三个业务场景接成一条时间线**，让同一张凭证从开票
走到违约，再让同一批账去对账、同一批读数去做碳核算，最后由第 31 章的判定器收口。

它不复制任何计算，全部调用 labs/ 里的函数（份额不变式用 Lab 3，贴息与追索用 Lab 4，
对账用 Lab 5，MRV 用 Lab 6，判定用 Lab 7），链上用 minichain。所以三处数字是同一个来源：
书里的、Lab 打印的、这条时间线里的。

    python3 -m scenario.run             # 十步，打印一页纸
    python3 -m scenario.run --json      # 机器可读
    python3 -m scenario.run --upto 6    # 只跑到第 6 步
"""

__all__ = ["deps", "story", "run"]
VERSION = "0.1.0"
