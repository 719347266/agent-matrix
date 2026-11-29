// Entirely fictional data shared by the navigation regressions and browser preview.
const base={gate:{allowed:true,user:"fictional-owner",state:"ready"},today:'2026-11-29',demo:false,generated_at:'12:00',items:[],threads:{},deliverables:{},inbox:[],commands:[],judgments:{},worker:{doing:[{n:5,kind:'item',step:'2/4 汇总示例数据',minutes:2}]},system:{listener:'运行中'},settings:{onboarded:true,run:{mode:'always',chosen:true,state:{on:true,text:'运行中'}}},memory:{},projects:[{id:1,name:'示例 App',color:'#5856d6'},{id:2,name:'官网改版',color:'#34c759'},{id:3,name:'内部工具',color:'#ff9f0a'}],people:[{name:'示例玻璃公司',kind:'客户',messages:3,meetings:[],chats:[],note:'合作方案需先确认报价',text:'## 是谁\n- 虚构客户，用于界面验收',dates:[{id:'fictional-date',what:'续约',date:'2027-01-31',next:'2027-01-31',left:63,remind:[7],on:true}]},{name:'示例猫咖',kind:'客户',messages:0,meetings:[],chats:[],dates:[]},{name:'示例同事',kind:'同事',meetings:['meeting-1'],chats:[]}],meetings:[{id:'meeting-1',topic:'示例产品周会',at:'2026-11-29 09:00',people:['示例同事'],url:'https://example.invalid/meeting'}],reminders:[{id:1,status:'open',kind:'wait',wait_for:'示例客户回复报价',then_do:'安排下一轮沟通',person:'示例玻璃公司',days:2}],settling_chats:[{title:'示例需求讨论',chat:'虚构会话',count:2,settle_in:1}]};
const item=(n,title,status,who,more={})=>({n,rid:'fake-'+n,title,status,who,created:'2026-11-29T08:00:00',updated:'2026-11-29T09:00:00',...more});
base.items=[
 item(1,'确认官网首页改版方案','进行中','AI',{project:2,plan:{state:'waiting',goal:'整理首页结构'},due:'2026-11-30'}),
 item(2,'回复示例玻璃公司：合作流程和参考价','待验收','AI',{origin:{kind:'邮件',group:'邮件',person:'示例玻璃公司',client:true},url:'https://example.invalid/delivery',due:'2026-12-01'}),
 item(3,'新版 App 登录页文案','卡住','AI',{project:1,blocker:'文案要不要提到会员价格？',due:'2026-11-29'}),
 item(4,'示例猫咖：确认合作安排','待确认','我',{origin:{kind:'邮件',group:'邮件',person:'示例猫咖',client:true}}),
 item(5,'整理本周数据看板','进行中','AI',{project:3,due:'2026-11-28'}),
 item(6,'更新帮助文档截图','未开始','AI',{project:2}),
 item(7,'安排测试版角色头像验收','未开始','我',{project:1,due:'2026-11-27'}),
 item(8,'支付申请跟进审核','未开始','我',{project:1,due:'2026-11-29'}),
 item(9,'给示例同事开仓库权限','未开始','我',{project:3,origin:{kind:'会议',group:'示例产品周会',meeting:'meeting-1'},due:'2026-12-02'}),
 item(10,'未知项目也能找到的事项','未开始','我',{project:999}),
 item(11,'准备材料（收在父事项里）','待验收','AI',{parent:7,project:1}),
 item(12,'隐藏事项不能进入列表或计数','待确认','AI',{hidden:true,project:1}),
 item(13,'已结束的合作方案','完成','AI',{project:2,finished:'2026-11-29'}),
 item(14,'已取消的旧计划','取消','我',{finished:'2026-11-27'}),
 item(15,'父事项结束后独立显示的后续工作','未开始','我',{parent:13}),
 item(16,'没有父事项的独立工作','未开始','AI',{parent:999}),
 item(17,'这是一条用于检查桌面长标题截断与按钮保持可点击的虚构事项'.repeat(6),'待确认','AI',{project:1})
];
for(const i of base.items){
 i.ownership=i.n===2?{kind:'client',client:'示例玻璃公司'}:i.n===4?{kind:'client',client:'示例猫咖'}:i.n===15?{kind:'personal'}:base.projects.some(p=>p.id===i.project)?{kind:'project',project_id:i.project}:{kind:'daily'};
 i.participants={initiator:null,executor:i.who==='我'?'本人':null,feedback:null,related:[]};
}
base.items.find(i=>i.n===2).participants={initiator:'示例玻璃公司',executor:'本人',feedback:'示例玻璃公司',related:['示例同事']};
base.items.find(i=>i.n===4).participants={initiator:null,executor:null,feedback:'示例猫咖',related:[]};
base.items.find(i=>i.n===9).participants.related=['示例同事'];
module.exports=base;
