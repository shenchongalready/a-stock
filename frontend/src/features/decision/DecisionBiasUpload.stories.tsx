import type { Story } from "@ladle/react";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { DecisionBiasUpload } from "./DecisionBiasUpload";

export const States: Story = () => (
  <div className="grid max-w-5xl gap-sp-4">
    <Card>
      <SectionHeader title="可保存复盘" />
      <CardBody>
        <DecisionBiasUpload
          accounts={[{ id: 1, label: "主账户" }, { id: 2, label: "打新账户" }]}
          accountId="1"
          fileName="broker-journal-202607.xlsx"
          onAccountChange={() => {}}
          onFileChange={() => {}}
          onSubmit={() => {}}
        />
      </CardBody>
    </Card>
    <Card>
      <SectionHeader title="无账户 · 禁止保存" />
      <CardBody>
        <DecisionBiasUpload
          accounts={[]}
          accountId=""
          fileName="broker-journal-202607.csv"
          onAccountChange={() => {}}
          onFileChange={() => {}}
          onSubmit={() => {}}
        />
      </CardBody>
    </Card>
  </div>
);
