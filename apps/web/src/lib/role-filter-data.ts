/* BOSS 直聘 7 维筛选字典：求职类型 / 薪资待遇 / 工作经验 / 学历要求 / 公司行业 / 公司规模。
   行业树取自 BOSS 直聘公开接口（/wapi/zpCommon/data/industry.json），15 个大类、134 个子类；
   其余分档与 BOSS 直聘筛选条件接口（/wapi/zpgeek/pc/all/filter/conditions.json）一致。 */

export const ANY = "不限";

export type RoleFacet = "jobType" | "salary" | "exp" | "edu" | "industry" | "scale";

export const FACET_LABELS: Record<RoleFacet, string> = {
  jobType: "求职类型",
  salary: "薪资待遇",
  exp: "工作经验",
  edu: "学历要求",
  industry: "公司行业",
  scale: "公司规模",
};

export const FACET_ORDER: readonly RoleFacet[] = ["jobType", "salary", "exp", "edu", "industry", "scale"];

export const FACET_OPTIONS: Record<RoleFacet, readonly string[]> = {
  jobType: ["不限", "全职", "兼职"],
  salary: ["不限", "3K以下", "3-5K", "5-10K", "10-20K", "20-50K", "50K以上"],
  exp: ["不限", "在校生", "应届生", "经验不限", "1年以内", "1-3年", "3-5年", "5-10年", "10年以上"],
  edu: ["不限", "初中及以下", "中专/中技", "高中", "大专", "本科", "硕士", "博士"],
  industry: ["不限"],
  scale: ["不限", "0-20人", "20-99人", "100-499人", "500-999人", "1000-9999人", "10000人以上"],
};

export type IndustryGroup = { group: string; items: readonly string[] };

export const INDUSTRY_GROUPS: readonly IndustryGroup[] = [
  { group: "互联网/AI", items: ["互联网", "电子商务", "计算机软件", "生活服务(O2O)", "企业服务", "医疗健康", "游戏", "社交网络与媒体", "人工智能", "云计算", "在线教育", "计算机服务", "大数据", "广告营销", "物联网", "新零售", "信息安全"] },
  { group: "电子/通信/半导体", items: ["半导体/芯片", "电子/硬件开发", "通信/网络设备", "智能硬件/消费电子", "运营商/增值服务", "计算机硬件"] },
  { group: "服务业", items: ["餐饮", "美容", "美发", "酒店/民宿", "休闲/娱乐", "运动/健身", "保健/养生", "家政服务", "旅游/景区", "婚庆/摄影", "宠物服务", "回收/维修", "其他生活服务"] },
  { group: "消费品/批发/零售", items: ["批发/零售", "进出口贸易", "食品/饮料/烟酒", "服装/纺织", "家具/家居", "家用电器", "日化", "珠宝/首饰", "其他消费品"] },
  { group: "房地产/建筑", items: ["装修装饰", "房屋建筑工程", "土木工程", "机电工程", "物业管理", "房地产中介/租赁", "建筑材料", "房地产开发经营", "建筑设计", "建筑工程咨询服务", "土地与公共设施管理"] },
  { group: "教育培训", items: ["培训/辅导机构", "职业培训", "学前教育", "学校/学历教育", "学术/科研"] },
  { group: "广告/传媒/文化/体育", items: ["文化艺术/娱乐", "体育", "广告/公关/会展", "广播/影视", "新闻/出版"] },
  { group: "制造业", items: ["通用设备", "专用设备", "电气机械/器材", "金属制品", "非金属矿物制品", "橡胶/塑料制品", "化学原料/化学制品", "仪器仪表", "自动化设备", "印刷/包装/造纸", "铁路/船舶/航空/航天制造", "计算机/通信/其他电子设备", "新材料", "其他制造业"] },
  { group: "专业服务", items: ["咨询", "财务/审计/税务", "人力资源服务", "法律", "检测/认证/知识产权", "翻译", "其他专业服务"] },
  { group: "制药/医疗", items: ["医疗服务", "医美服务", "医疗器械", "IVD", "生物/制药", "医药批发零售", "医疗研发外包"] },
  { group: "汽车", items: ["新能源汽车", "汽车智能网联", "汽车经销商", "汽车后市场", "汽车研发/制造", "汽车零部件", "摩托车/自行车制造"] },
  { group: "交通运输/物流", items: ["即时配送", "快递", "公路物流", "同城货运", "跨境物流", "装卸搬运和仓储业", "客运服务", "港口/铁路/公路/机场"] },
  { group: "能源/化工/环保", items: ["光伏", "储能", "动力电池", "风电", "其他新能源", "环保", "化工", "电力/热力/燃气/水利", "石油/石化", "矿产/地质", "采掘/冶炼"] },
  { group: "金融", items: ["互联网金融", "银行", "投资/融资", "证券/期货", "基金", "保险", "租赁/拍卖/典当/担保", "信托", "财富管理", "其他金融业"] },
  { group: "政府/非营利组织/其他", items: ["农/林/牧/渔", "非营利组织", "政府/公共事业", "其他行业"] },
];

/* 招聘来源没有提供行业与规模字段：这两维只能筛选「有值」的岗位，
   选中后没有任何岗位能命中时由页面明确说明原因，不假装筛到了什么。 */
export const UNSUPPORTED_FACETS: readonly RoleFacet[] = ["industry", "scale"];

export type RoleFilters = {
  city: string;
  jobType: string;
  salary: string;
  exp: string;
  edu: string;
  industry: string;
  scale: string;
};

export const DEFAULT_FILTERS: RoleFilters = {
  city: "全国",
  jobType: ANY,
  salary: ANY,
  exp: ANY,
  edu: ANY,
  industry: ANY,
  scale: ANY,
};

export function activeFilterCount(filters: RoleFilters): number {
  let count = filters.city === "全国" ? 0 : 1;
  for (const facet of FACET_ORDER) if (filters[facet] !== ANY) count += 1;
  return count;
}

export function facetTriggerLabel(facet: RoleFacet, value: string): string {
  if (value === ANY) return FACET_LABELS[facet];
  return facet === "exp" && value === "在校生" ? "在校生 (实习)" : value;
}
