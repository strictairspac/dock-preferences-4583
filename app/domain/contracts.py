PROFILE = {
    "title": "夜汀仓交·到仓时窗推荐",
    "summary": "夜汀仓交的夜班收货组按车辆条件、到达估计和历史交接回执为承运队推荐可卸货的月台时窗。封台会即时移除推荐项，跨午夜重叠预订共用同一物理装卸位。",
    "direction": "时效个性化与实时月台履约",
    "object": "承运队卸货偏好回执、月台时窗与跨日预约",
    "outcome": "附偏好证据、封台影响、预约状态和冲突说明的卸车交接凭证",
    "workflow": [
        "19:10 夜仓同步月台可用窗口与车辆长度限制。",
        "20:00 入仓操作员登记计划工作量和最早到达分钟。",
        "20:10 值班员查验卸车条件后按过去回执推荐月台。",
        "23:20 承运队锁定预排窗口，跨午夜的重叠班次同时被占用。",
        "00:10 检修临时封台，已约车辆标为待协调，后续推荐切走。",
        "02:30 库务员提交卸车回执，下一班偏好自动更新。",
    ],
}

RECORDS = [
    {"id": "D-218", "kind": "slot", "lane": "orchid", "zone": "north", "start": 1410, "end": 1500, "max_cm": 990,
     "temperature": "ambient", "pallets_per_hour": 32, "state": "open"},
    {"id": "D-226", "kind": "slot", "lane": "reed", "zone": "south", "start": 1400, "end": 1485, "max_cm": 900,
     "temperature": "ambient", "pallets_per_hour": 25, "state": "open"},
    {"id": "D-232", "kind": "slot", "lane": "orchid", "zone": "north", "start": 1470, "end": 1550, "max_cm": 990,
     "temperature": "ambient", "pallets_per_hour": 32, "state": "open"},
    {"id": "D-915", "kind": "slot", "lane": "granite", "zone": "cold", "start": 1420, "end": 1510, "max_cm": 1100,
     "temperature": "chilled", "pallets_per_hour": 28, "state": "open"},
    {"id": "H-101", "kind": "reservation", "lane": "orchid", "zone": "north", "carrier": "swift", "slot": "historic-1",
     "start": 810, "end": 850, "finished_at": 840, "status": "completed", "on_time": True},
    {"id": "H-102", "kind": "reservation", "lane": "orchid", "zone": "north", "carrier": "swift", "slot": "historic-2",
     "start": 910, "end": 950, "finished_at": 940, "status": "completed", "on_time": True},
    {"id": "H-103", "kind": "reservation", "lane": "reed", "zone": "south", "carrier": "swift", "slot": "historic-3",
     "start": 920, "end": 960, "finished_at": 980, "status": "completed", "on_time": False},
    {"id": "H-104", "kind": "reservation", "lane": "reed", "zone": "south", "carrier": "marsh", "slot": "historic-4",
     "start": 1010, "end": 1050, "finished_at": 1030, "status": "completed", "on_time": True},
]

POLICY = {"carrier_by_actor": {"demo-viewer": "swift", "marsh-driver": "marsh"},
          "lookback_minutes": 2160, "decay_window": 480, "shrinkage": 2, "preference_minutes": 90,
          "valid_temperatures": ["ambient", "chilled"], "turnaround_minutes": 10}
OTHER_POLICY = {**POLICY, "lookback_minutes": 1000}
BASE = {"eta": 1405, "close": 1510, "truck_cm": 870, "pallets": 24, "temperature": "ambient", "minute": 1300}
DEMOS = [(BASE, "D-218"), ({**BASE, "temperature": "chilled"}, "D-915"),
         ({**BASE, "truck_cm": 1700}, None), ({**BASE, "close": 1410}, None)]
COMMANDS = {"reserve_dock": "预约当前仍可用的月台时窗，按实际卸车区间防止跨窗口冲突。",
            "cancel_dock": "承运队取消自己的预约，立即释放装卸位。",
            "apply_blackout": "封闭一段跨日月台时间，标记受影响的未完成预约。",
            "complete_unload": "核对当前预约和完卸时间，写回一次承运队到仓偏好样本。"}
VIEWER_COMMANDS = ("reserve_dock", "cancel_dock")
PUBLISHER_COMMANDS = ("apply_blackout", "complete_unload")
