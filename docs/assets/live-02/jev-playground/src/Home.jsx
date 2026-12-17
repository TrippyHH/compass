import { NeuralSignal } from "./components/NeuralSignal";
import { Button } from "./components/ui/button";
import { Icon } from "./components/Icon";
const courses = [
  [
    "mechanisms",
    "原理与机制",
    "跟着一份请求，理解模型如何交回答案。",
    [
      ["五种决策输出机制", "./decision-output-lab/index.html", "交互演示"],
      ["四家决策 API 对照", "./topics/api-comparison.html", "接口与代码"],
    ],
  ],
  [
    "evidence",
    "场景与实证",
    "从真实业务中的成本、耗时与效果看适用边界。",
    [["决策模型的企业应用场景", "./topics/applications.html", "业务案例"]],
  ],
  [
    "demo",
    "调用与验证",
    "编辑请求，比较判断结果与运行表现。",
    [["JEV Playground", "./playground/index.html", "在线实验"]],
  ],
  [
    "engineering",
    "架构与调优",
    "把失败样本变成可验证的改进。",
    [["决策模型怎么调优", "./topics/tuning.html", "方法与代码"]],
  ],
];
export function Home() {
  return (
    <div className="home container">
      <section className="home-hero neural-hero">
        <div className="hero-copy">
          <h1>Jev 与决策 AI</h1>
          <p>从信号流动，到一次清晰的判断。</p>
          <Button asChild size="lg">
            <a href="./playground/index.html">
              进入 Playground
              <Icon name="arrow_forward" />
            </a>
          </Button>
        </div>
        <NeuralSignal />
        <a className="hero-directory-link" href="#chapters">
          探索课程
        </a>
      </section>
      <section id="chapters" className="course-directory">
        <div className="section-title">
          <h2>课程内容</h2>
          <p>按主题阅读，也可以直接进入实验。</p>
        </div>
        <div className="directory-layout">
          <aside>
            <p>这节课的学习路径</p>
            <ol>
              <li>理解输出机制</li>
              <li>比较接口与证据</li>
              <li>运行并改进请求</li>
            </ol>
            <details id="concepts">
              <summary>概念与演进 · 筹备中</summary>
              <p>Jev、System One 与决策 AI 的关系，以及产品演进。</p>
            </details>
            <details id="next-steps">
              <summary>趋势与行动 · 筹备中</summary>
              <p>选型方法与后续验证条件。</p>
            </details>
          </aside>
          <div>
            {courses.map(([id, title, desc, items]) => (
              <section className="course-row" id={id} key={id}>
                <div>
                  <h3>{title}</h3>
                  <p>{desc}</p>
                </div>
                <ul>
                  {items.map(([name, url, type]) => (
                    <li key={url}>
                      <a href={url}>
                        <span>
                          {name}
                          <small>{type}</small>
                        </span>
                        <Icon name="arrow_forward" />
                      </a>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        </div>
      </section>
      <section className="home-cases" id="reading">
        <h2>从业务案例开始</h2>
        <div>
          {[
            ["Jack & Jill", "候选人匹配评分", "jack-jill"],
            ["Instant Studio", "视频草稿质检", "instant-studio"],
            ["Sierra", "客服下一步动作", "sierra"],
          ].map(([title, desc, id]) => (
            <a href={`./topics/applications.html#${id}`} key={id}>
              <h3>{title}</h3>
              <p>{desc}</p>
              <span>
                阅读案例
                <Icon name="arrow_forward" />
              </span>
            </a>
          ))}
        </div>
      </section>
    </div>
  );
}
