"use client";

import { CheckCircleTwoTone, CloseCircleTwoTone } from "@ant-design/icons";
import { Alert, App, Button, Modal, Radio, Space, Typography } from "antd";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

interface QuizData {
  stage: string;
  pass_score: number;
  best: number | null;
  tries: number;
  questions: { q: string; options: string[] }[];
}
interface QuizResult {
  score: number;
  passed: boolean;
  best: number;
  pass_score: number;
  results: { correct: boolean; answer: number; chosen: number; explain: string }[];
}

/** 學員作答小測驗：交卷後顯示分數、每題正確答案與解說。 */
export default function QuizModal({ eid, stage, onClose, onDone }: { eid: number; stage: string | null; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [quiz, setQuiz] = useState<QuizData | null>(null);
  const [answers, setAnswers] = useState<(number | null)[]>([]);
  const [result, setResult] = useState<QuizResult | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setQuiz(null);
    setResult(null);
    if (!stage) return;
    api<QuizData>(`/api/training/enrollments/${eid}/quiz/${stage}`)
      .then((q) => {
        setQuiz(q);
        setAnswers(q.questions.map(() => null));
      })
      .catch((e) => message.error((e as Error).message));
  }, [eid, stage, message]);

  async function submit() {
    if (answers.some((a) => a === null)) {
      message.warning("每一題都要作答");
      return;
    }
    setBusy(true);
    try {
      const r = await api<QuizResult>(`/api/training/enrollments/${eid}/quiz/${stage}`, { method: "POST", json: { answers } });
      setResult(r);
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function retry() {
    setResult(null);
    setAnswers((a) => a.map(() => null));
  }

  return (
    <Modal
      open={!!stage}
      title={quiz ? `小測驗：${quiz.stage}（${quiz.pass_score} 分及格）` : "小測驗"}
      onCancel={onClose}
      width={760}
      destroyOnClose
      footer={
        result ? (
          <Space>
            {!result.passed && <Button onClick={retry} data-testid="tr-quiz-retry">重考</Button>}
            <Button type="primary" onClick={onClose}>關閉</Button>
          </Space>
        ) : (
          <Space>
            <Button onClick={onClose}>取消</Button>
            <Button type="primary" loading={busy} onClick={submit} data-testid="tr-quiz-submit">交卷</Button>
          </Space>
        )
      }
    >
      {result && (
        <Alert
          style={{ marginBottom: 12 }}
          type={result.passed ? "success" : "error"}
          showIcon
          data-testid="tr-quiz-result"
          message={`${result.score} 分，${result.passed ? "及格" : "不及格"}（最高 ${result.best} 分）`}
        />
      )}
      {quiz && !result && quiz.tries > 0 && (
        <Typography.Paragraph type="secondary">已作答 {quiz.tries} 次，最高 {quiz.best} 分</Typography.Paragraph>
      )}
      <Space direction="vertical" style={{ width: "100%" }} size={16}>
        {quiz?.questions.map((q, i) => {
          const r = result?.results[i];
          return (
            <div key={i} data-testid={`tr-quiz-q-${i}`}>
              <Typography.Text strong>
                {r && (r.correct ? <CheckCircleTwoTone twoToneColor="#52c41a" /> : <CloseCircleTwoTone twoToneColor="#ff4d4f" />)} {i + 1}. {q.q}
              </Typography.Text>
              <Radio.Group
                style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 6 }}
                value={answers[i]}
                disabled={!!result}
                onChange={(e) => setAnswers((a) => a.map((x, j) => (j === i ? e.target.value : x)))}
              >
                {q.options.map((o, k) => (
                  <Radio key={k} value={k} data-testid={`tr-quiz-q-${i}-${k}`}>
                    <span style={r && r.answer === k ? { color: "#389e0d", fontWeight: 600 } : undefined}>{o}</span>
                  </Radio>
                ))}
              </Radio.Group>
              {r && !r.correct && r.explain && <Typography.Paragraph type="secondary" style={{ margin: "4px 0 0 24px" }}>{r.explain}</Typography.Paragraph>}
            </div>
          );
        })}
      </Space>
    </Modal>
  );
}
