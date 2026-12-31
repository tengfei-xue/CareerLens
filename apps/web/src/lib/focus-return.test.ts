import assert from "node:assert/strict";
import test from "node:test";
import { chooseFocusReturnTarget, rememberFocusOpener } from "./focus-return.ts";

type Target = { focus: () => void; isConnected: boolean };
const always = () => true;
const never = () => false;
const body = { tagName: "BODY" };

function opener(connected = true) {
  const calls = { focus: 0 };
  return { element: { focus: () => { calls.focus += 1; }, isConnected: connected }, calls };
}

test("焦点无处可去时，浮层关闭后回到打开它的控件", () => {
  const store = { current: null as null | Target };
  const { element } = opener();
  rememberFocusOpener(store, element);
  assert.equal(chooseFocusReturnTarget(store, null, body, always), element);
  assert.equal(store.current, null);
});

test("用户已经主动把焦点移到别处时，不抢回焦点", () => {
  const store = { current: null as null | Target };
  const { element, calls } = opener();
  rememberFocusOpener(store, element);
  const elsewhere = { closest: () => null };
  assert.equal(chooseFocusReturnTarget(store, elsewhere, body, always), null);
  assert.equal(calls.focus, 0);
});

/* 真实场景里 opener 是菜单里的按钮（随菜单收起而隐藏），fallback 是菜单标题（始终可见）。
   这里用 isUsable 精确表达"谁可见"，而不是一律判定不可用。 */
test("触发控件已隐藏时，退回到它所在菜单的可见入口", () => {
  const store = { current: null as null | Target };
  const { element, calls } = opener();
  const { element: summary } = opener();
  rememberFocusOpener(store, element);
  const isUsable = (target: Target) => target === summary;
  assert.equal(chooseFocusReturnTarget(store, null, body, isUsable, summary), summary);
  assert.equal(calls.focus, 0);
});

test("触发控件与替代入口都不可用时不做任何事", () => {
  const store = { current: null as null | Target };
  const { element } = opener();
  const { element: summary } = opener();
  rememberFocusOpener(store, element);
  assert.equal(chooseFocusReturnTarget(store, null, body, never, summary), null);
});

test("没有记录触发控件时不会报错", () => {
  const store = { current: null as null | Target };
  assert.equal(chooseFocusReturnTarget(store, null, body, always), null);
});

test("只记录可聚焦的元素", () => {
  const store = { current: null as null | Target };
  rememberFocusOpener(store, { textContent: "不可聚焦" });
  assert.equal(store.current, null);
});
