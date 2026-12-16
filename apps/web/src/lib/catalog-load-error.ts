/* 读取失败时页面上只有「重试读取」，用户不知道失败后还能做什么。
   这里把「发生了什么」和「现在还能做什么」写成可测的文案，页面直接引用。 */

export type CatalogLoadFailure = { title: string; detail: string };

export function catalogLoadFailure(resultsOnly: boolean): CatalogLoadFailure {
  return resultsOnly
    ? {
        title: "报告记录暂时读不到",
        detail: "已保存的报告没有受影响，只是这次没能读取。可以重试读取，或先去准备记录查看正在进行的准备。",
      }
    : {
        title: "准备记录暂时读不到",
        detail: "已有的准备没有受影响，只是这次没能读取。可以重试读取，或直接开始一项新的准备。",
      };
}
