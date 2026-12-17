import {OPTIONS,argmax} from './model.mjs';
export const mechanisms = [
 {title:'让模型写答案',term:'生成选项',summary:'模型输出一个字母，程序再查表，还原成业务答案。',steps:['编成选择题','模型比较选项','生成一个字母','程序查映射表','返回业务答案'],difference:'多了一次“写出字母 → 读取字母”的交接。',gain:'容易接入已有的文本生成接口。',cost:'需要限制输出格式，并处理无法解析的答案。',object:'选项打字机'},
 {title:'直接读选项概率',term:'读取词表概率',summary:'沿用会写文字的模型，直接取出 A、B、C 的分数。',steps:['编成选择题','取得文字分数','取出 A、B、C','换成候选概率','返回业务答案'],difference:'和①可以共用同一个模型；服务端取分数后直接返回。',gain:'可以交付所有候选的概率，省去字母文本的解析。',cost:'需要能读取模型分数；标签如何编码也会影响结果。',object:'词表选通台'},
 {title:'只保留答案出口',term:'压缩答案头',summary:'把输出部分改成有限个答案位置，每个位置对应本次的一个选项。',steps:['分配答案位置','模型理解任务','给答案位置打分','排除空位置','返回业务答案'],difference:'②从文字出口取分；③使用专门为选项准备的小型出口。',gain:'减少输出部分的计算量。',cost:'需要专门改造或训练；候选数受到答案位置容量的限制。',object:'答案槽位压印机'},
 {title:'给每个候选打分',term:'候选评分头',summary:'每个候选都带着自己的内容，由同一个评分模块进行评估。',steps:['给候选留读数点','一起理解候选','共用评分模块','比较全部候选','返回业务答案'],difference:'③按答案位置出分；④从每个候选自己的读数点取信息再评分。',gain:'可用同一套评分参数处理本次传入的不同候选。',cost:'候选的措辞、数量和长度都会影响处理与效果。',object:'候选比较仪'},
 {title:'相关问题一起判断',term:'联合多字段决策',summary:'类别、紧急程度和是否升级先交换信息，再分别选择答案。',steps:['装入三个问题','分别找相关信息','问题之间交换信息','各自比较候选','返回整组答案'],difference:'重点是多个问题之间的信息交流；内部仍然可以使用④的候选评分。',gain:'相关问题可以共享证据，利用彼此的线索。',cost:'问题相互影响；业务上的硬性规则仍需程序校验。',object:'三路联动调音台'}
];
export const sources = [
 ['Together · Tev1','https://www.together.ai/models/tev1-4b-experimental','字母生成与业务键映射'],
 ['Upstage · Solar Decide','https://console.upstage.ai/api/systemone','从单个字母对应的模型分数读取答案'],
 ['Perplexity · pplx-decider-v1.2','https://huggingface.co/perplexity-ai/pplx-decider-v1.2','有限答案位置的专用输出头'],
 ['Laya · ModernBERT','https://laya.studio/learn/modernbert','候选标记与共享评分模块'],
 ['Cloudflare · Clef','https://huggingface.co/Cloudflare/clef/blob/main/joint_schema_model.py','候选取证、字段交互与分别评分']
];
export const questionLabels={category:'工单类别',priority:'紧急程度',escalate:'转交值班工程师'};
export function ticketFor(state){return state.evidence<.5?'登录文档使用旧参数；改用新参数后可以正常登录。':'线上登录返回 500；多人持续无法登录，需要尽快处理。';}
export function requestFor(state,mode){
 return {state:{ticket:ticketFor(state)},questions:{
 category:Object.fromEntries(OPTIONS.slice(0,mode===3&&state.extra?4:3).map(o=>[o.key,o.label])),
 priority:{normal:'普通',urgent:'紧急'},
 escalate:{no:'否',yes:'是'}}};
}
const rounded=n=>Number(n.toFixed(3));
export function responseFor(mode,m){
 if(mode===4){const keys=[['docs','bug','support'],['normal','urgent'],['no','yes']];return {answers:Object.fromEntries(Object.keys(questionLabels).map((field,i)=>[field,{value:keys[i][argmax(m.fieldProbabilities[i])],probabilities:Object.fromEntries(keys[i].map((k,j)=>[k,rounded(m.fieldProbabilities[i][j])]))}]))};}
 const value=m.options[m.winner].key;
 return {answers:{category:mode===0?{value}:{value,probabilities:Object.fromEntries(m.options.map((o,i)=>[o.key,rounded(m.probability[i])]))}}};
}
// JSON objects below are a readable explanation of an adapter and its data, not vendor wire formats.
export function lessonFrame(mode,step,state,m){
 const request=requestFor(state,mode), options=m.options, ticket=request.state.ticket;
 const map=Object.fromEntries(options.map(o=>[o.code,o.key]));
 const prompt={task:'根据工单选择类别，只输出 A、B 或 C。',ticket,options:Object.fromEntries(options.map(o=>[o.code,o.label]))};
 const scores=Object.fromEntries(options.map((o,i)=>[o.code,rounded(m.logits[i])]));
 const probs=Object.fromEntries(options.map((o,i)=>[o.code,rounded(m.probability[i])]));
 const winner=options[m.winner];
 const frame=(actor,from,explain,label,data,next,note='',type='json')=>({actor,from,explain,label,data,next,note,type});
 if(mode===0)return [
 frame('服务端适配代码','公共请求中的 state.ticket 和 questions.category','把工单、问题和候选拼成一份选择题。同时保存字母与业务键的对应关系。','准备给模型的内容',{model_input:prompt,answer_map:map},'模型接下来读取这份选择题。','这里用 JSON 展示拼装结果；实际接口可能把它序列化为提示词。'),
 frame('模型','上一步的 model_input','模型读取整道题，在准备回答的位置算出各种文字的分数。这里只跟踪 A、B、C。','允许输出的三个字母及其分数',scores,'接下来按输出规则选一个字母。','分数只是比较大小的内部数值，可以为负；它还不是概率。'),
 frame('模型的输出程序','上一步的 A、B、C 分数','本例限制只能输出 A、B、C，并取分数最高的字母，交回一段文本。','模型交回的文本',winner.code,'业务代码拿到的仍然是字母，需要查表。','示例显式限制可输出字符；只写提示词无法提供同等格式保证。','text'),
 frame('服务端适配代码','上一步的文本，以及第 1 步保存的 answer_map','读出字母，查找这次请求的映射表。于是字母恢复成了业务系统认识的键。','查表结果',{received_text:winner.code,answer_map:map,resolved_value:winner.key},'把还原后的业务键装进响应。'),
 frame('业务 API','上一步的 resolved_value','程序返回类别答案。下游业务可以按这个键分派工单。','响应片段 · category',responseFor(mode,m),'这条路线的关键：先得到文本，再解析成业务答案。','一枚字母没有携带完整概率。其余两个问题可按同样方式读出；如何批处理取决于实现。')
 ][step];
 if(mode===1)return [
 frame('服务端适配代码','公共请求中的工单与类别候选','同样把候选写成 A、B、C，并保存映射。区别出现在模型准备交回答案的时候。','准备给模型的内容',{model_input:prompt,answer_map:map},'接下来读模型给文字的分数。','示例假设 A、B、C 在当前输入中各是一枚文字单元，实际接入时需要检查。'),
 frame('模型 + 服务端读数代码','上一步的 model_input','会生成文字的模型有一个“文字出口”：给它能输出的文字逐个打分。服务端可以在生成文本前取得这些分数。','文字出口的分数 · 缩小示意',{A:rounded(m.vocab[0]),B:rounded(m.vocab[1]),C:rounded(m.vocab[2]),x:m.vocab[3],y:m.vocab[4],z:m.vocab[5]},'只取本次答案用到的 A、B、C。','真正的文字集合很大，此处只画 6 项；实现也可直接计算所需位置。'),
 frame('服务端读数代码','上一步的文字分数','按候选映射取出 A、B、C。x、y、z 与这道题的候选无关，排除在比较范围之外。','取出的候选分数',scores,'把候选分数换成一组总和为 100% 的概率。'),
 frame('模型服务的结果处理','上一步的三个候选分数','用通用的数值转换，把分数变成三个候选之间的概率。最高分仍对应最高概率。','只在 A、B、C 之间比较',probs,'按映射把概率上的字母换成业务键。','概率仅针对给定候选；高概率不能证明业务判断一定正确。显示值有四舍五入。','probability'),
 frame('业务 API','上一步的候选概率，以及第 1 步的 answer_map','直接选择最高概率的候选并返回。整个过程中可以不生成字母文本。','响应片段 · category',responseFor(mode,m),'与①对照：模型可以相同，程序取结果的方式不同。','这里只跟踪 category；其余问题的读出可按同样方式组织。')
 ][step];
 if(mode===2)return [
 frame('服务端适配代码','公共请求中的工单与类别候选','给每个候选分配一个答案位置。位置只负责对应本次候选，位置 1 下次可以代表别的业务。','给模型的任务与答案位置',{ticket,question:'工单属于哪类？',answer_slots:{'1':{key:'docs',meaning:'文档修订'},'2':{key:'bug',meaning:'产品缺陷'},'3':{key:'support',meaning:'使用咨询'}},unused_slots:[4,5,6]},'模型先读取工单及每个位置对应的含义。','演示只有 6 个位置，实际容量由模型设计决定。'),
 frame('模型的主体部分','上一步的工单、问题和 answer_slots','模型一起处理工单和三个选项，将任务信息留在内部计算状态中。专用出口会读取这份状态。','本次处理范围',{read_ticket:ticket,read_question:'工单属于哪类？',read_options:['文档修订','产品缺陷','使用咨询'],next:'把内部计算状态交给专用答案出口'},'接下来直接为答案位置打分。','这里的 JSON 是处理范围说明。内部状态实际由数字组成，不会真的生成这份中文说明。'),
 frame('专用答案出口','上一步的内部计算状态','输出部分只负责有限个答案位置，无需为所有可生成文字都计算分数。','答案位置的读数',{slot_scores:{'1':rounded(m.logits[0]),'2':rounded(m.logits[1]),'3':rounded(m.logits[2])},unused_slots:[4,5,6]},'把没有绑定候选的空位置排除。','“答案头”就是模型最后负责输出分数的部分。减小这部分不等于省去整个模型的计算。'),
 frame('模型服务的结果处理','上一步的位置分数与本次使用的位置','只允许位置 1、2、3 参加比较，再把它们的分数换成概率。4、5、6 不能成为答案。','有效答案位置的概率',Object.fromEntries(options.map((o,i)=>['位置 '+(i+1),rounded(m.probability[i])])), '选出最高概率的位置，再查本次的业务键。','空位置即使有读数，也不能混入本次候选集合。','probability'),
 frame('业务 API','上一步的位置概率，以及第 1 步的位置映射','按本次映射还原业务键，交回与②相同形状的响应。','响应片段 · category',responseFor(mode,m),'差别藏在内部：这里使用专门的答案出口。','②③的响应可以长得一样；仅看 API 响应，无法判断内部采用哪种机制。')
 ][step];
 if(mode===3)return [
 frame('服务端适配代码','公共请求中的工单与类别候选','每个候选保留业务键和含义，并在输入中安排一个可读位置，用于取回与这个候选相关的信息。','候选与各自的读数点',{ticket,question:'工单属于哪类？',candidates:options.map((o,i)=>({key:o.key,meaning:o.label,read_at:'候选 '+(i+1)+' 后'}))},'模型一起读工单与这些候选。','read_at 是方便教学的记法，表示实际输入中的标记位置；它不属于统一业务 API。'),
 frame('模型','上一步的完整任务与全部候选','候选描述和工单一起参与处理。处理结束后，每个候选的读数点都带有与当前任务相关的信息。','从哪些位置取信息',options.map((o,i)=>({key:o.key,read_from:'候选 '+(i+1)+' 后',send_to:'同一个评分模块'})), '把每个读数点的信息交给同一套评分参数。','这些信息实际是数字，不需要先生成一段候选分析文字。'),
 frame('共享评分模块','上一步每个候选读数点的信息','同一个模块分别为各候选打一个分。新增业务标签时，可以复用这套评分参数。','同一模块给出的候选分数',Object.fromEntries(options.map((o,i)=>[o.key,rounded(m.logits[i])])), '比较本次的全部候选。','图里的扫描动作方便逐项讲解；实际评分可以并行。'),
 frame('模型服务的结果处理','上一步每个候选的分数','把本次所有候选的分数换成概率。可以增加“其他”，观察比较范围变化后的结果。','当前候选集合的概率',Object.fromEntries(options.map((o,i)=>[o.key,rounded(m.probability[i])])), '把最高概率候选自身的业务键返回。','演示保持旧分数不变来观察集合变化；真实模型中，增加候选也可能改变旧分数。','probability'),
 frame('业务 API','上一步带业务键的候选概率','直接返回获选候选的业务键。评分模块可以继续处理下一次请求传入的其他候选。','响应片段 · category',responseFor(mode,m),'这里复用的是同一个评分模块，候选内容来自每次请求。','动态候选仍受输入长度和服务容量限制。')
 ][step];
 const evidence=state.evidence<.5?{category:['文档使用旧参数'],priority:['改用新参数后可以正常登录'],escalate:['改用新参数后可以正常登录']}:{category:['登录返回 500'],priority:['多人持续无法登录'],escalate:['多人持续无法登录','需要尽快处理']};
 return [
 frame('服务端适配代码','公共请求中的同一张工单与全部三个问题','这次一起跟踪 category、priority、escalate。每个问题保留自己的候选集合。','装入同一个模型任务',request,'模型为每个问题收集相关信息。','前四段为了看清读出只跟踪类别；这一段把镜头扩展到三个问题。'),
 frame('模型中的信息提取部分','上一步的工单和三个问题','三个问题关注同一段工单里的不同线索。先为每个问题整理相关信息，供后续判断使用。','相关线索 · 用原文片段帮助理解',evidence,'让这些问题在做最终选择前交换信息。','原文片段用于解释信息来源；真实内部结果是数字表示，不是模型实际返回的解释文本。'),
 frame('模型中的问题交互部分','上一步各问题的信息','判断紧急程度时，可以参考类别相关的线索；判断是否转交时，也可以参考紧急程度相关的信息。交流发生在选定答案之前。','问题之间可读取的信息',{exchange:state.joint?'开启':'关闭',category:state.joint?['自己的信息','紧急程度的信息','转交需求的信息']:['自己的信息'],priority:state.joint?['自己的信息','类别的信息','转交需求的信息']:['自己的信息'],escalate:state.joint?['自己的信息','类别的信息','紧急程度的信息']:['自己的信息']},'各问题利用更新后的信息，分别比较自己的候选。','可切换交流开关观察教学数值变化。这里没有“先定类别，再用 if 判断紧急程度”的硬编码链条。'),
 frame('各问题的评分模块','上一步交流后的信息','类别在三项中选，紧急程度在两项中选，是否转交也在两项中选。每组概率各自合计 100%。','三个问题分别比较',responseFor(mode,m).answers,'把三组答案装进同一个响应。','信息交流可能改变多个答案；演示数值的变化不代表效果一定改善。','fields'),
 frame('业务 API','上一步的三组候选概率','一次交付整组答案。业务代码仍需检查跨字段的硬规则，然后决定是否执行工单分派。','完整响应',responseFor(mode,m),'一起提交多个问题，与内部让问题交流，是两个不同的设计点。','接口支持多问，不能据此推断内部使用联合头。联合计算也不自动保证业务规则成立。')
 ][step];
}
