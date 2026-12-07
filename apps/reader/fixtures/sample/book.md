---
aiedu_reader:
  schema: aiedu.reader.markdown.v1
  task_id: "demo-task"
  artifact_id: "demo-artifact"
  version_id: "demo-version"
  version: 1
  quality_scope: "correctness_only.v1"
  delivery_status: "draft"
---

# 定积分阅读样例

## 一、黎曼和

设 $f(x)$ 在 $[a,b]$ 上连续。黎曼和可以写成

$$
S_n=\sum_{k=1}^{n} f(\xi_k)\Delta x.
$$

> 阅读时先确认分割与取样点。

## 二、题答

1. 计算 $\int_0^1 x^2\,dx$。

参考答案：$\frac{1}{3}$。

| 方法 | 结果 |
| --- | --- |
| 牛顿—莱布尼茨 | 1/3 |

```ts
const answer = 1 / 3;
```

```mermaid
graph LR
  A[分割] --> B[取样]
  B --> C[求极限]
```

![示意图](assets/diagram.svg)
## 三、兼容公式

设 \(n\ge1\)，定义

\[
S_n=\sum_{k=1}^{n}\left(\frac{n}{n^2+k^2}+\frac{1}{n+k}\right).
\]

求 \(\lim_{n\to\infty}S_n\)。

1. 第一道兼容公式题。

2. 第二道兼容公式题。

$$
\begin{matrix}a&b\\c&d\end{matrix}$$后文
