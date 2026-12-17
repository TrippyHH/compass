import { Button } from "./components/ui/button";
import { Input } from "./components/ui/input";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "./components/ui/tabs";
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogTitle,
  DialogDescription,
} from "./components/ui/dialog";
export function Components() {
  return (
    <div className="container component-page">
      <h1>组件与状态</h1>
      <section>
        <h2>操作</h2>
        <div className="toolbar">
          <Button>主操作</Button>
          <Button variant="outline">次操作</Button>
          <Button variant="ghost">文字操作</Button>
          <Button disabled>处理中…</Button>
        </div>
      </section>
      <section>
        <h2>输入</h2>
        <label>
          模型名称
          <Input placeholder="输入模型 ID" />
        </label>
        <label>
          校验错误
          <Input aria-invalid defaultValue="无效输入" />
        </label>
        <p className="error-message">请检查输入。</p>
      </section>
      <section>
        <h2>页签与弹窗</h2>
        <Tabs defaultValue="one">
          <TabsList>
            <TabsTrigger value="one">概览</TabsTrigger>
            <TabsTrigger value="two">详情</TabsTrigger>
          </TabsList>
          <TabsContent value="one">概览内容</TabsContent>
          <TabsContent value="two">详情内容</TabsContent>
        </Tabs>
        <Dialog>
          <DialogTrigger asChild>
            <Button variant="outline">打开弹窗</Button>
          </DialogTrigger>
          <DialogContent>
            <DialogTitle>示例弹窗</DialogTitle>
            <DialogDescription>
              支持键盘、Escape 关闭与焦点回收。
            </DialogDescription>
          </DialogContent>
        </Dialog>
      </section>
    </div>
  );
}
