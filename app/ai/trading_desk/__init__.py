"""The AI trading desk: a model proposes and reviews, plain code tests and decides. Paper only.

research  (model, or a built-in list)  proposes at most five rules as validated rule specs
quant     (code)                       tests each on the practice window with real costs
skeptic   (code)                       re-runs every survivor from the files on disk and checks it cannot see the future
exam      (code)                       the sealed window, once per rule, ever
coach     (model)                      one lesson a run; commentary only
head      (code)                       the brief
risk wall (code)                       kill switch, size, stop and drawdown, checked before every paper order

No model computes a statistic, changes a verdict, places a real order or sees a sealed-window result.
"""
