// Single source of truth for venue definitions, defaults, rate-limit rules, and API protocol.
globalThis.SJTU_BOOKING_RULES = {
  "schoolOrigin": "https://sports.sjtu.edu.cn",
  "venues": {
    "east": {
      "name": "东区网球场",
      "id": "3466293b-a7d8-45be-a918-8526e3bed4c5"
    },
    "huxiaoming": {
      "name": "胡晓明网球场",
      "id": "0c6edc93-87ac-41b0-9895-6b66fda93fe5"
    }
  },
  "openHour": 7,
  "closeHour": 22,
  "courtCount": 8,
  "huxiaomingIndoorCourts": [
    6,
    7
  ],
  "bookingDaysAhead": 7,
  "releaseHour": 12,
  "dateTabReadyCount": 7,
  "defaultMonitorStartHour": 17,
  "defaultCheckIntervalSeconds": 20,
  "minCheckIntervalSeconds": 10,
  "autoOrderRetryCooldownSeconds": 60,
  "rateLimitRetryTime": "00:10",
  "rushAttemptWindowSeconds": 60,
  "maxRushTimeSlots": 7,
  "rushDefaults": {
    "venue": "east",
    "scope": "all",
    "court": 4,
    "times": [
      "21:00-22:00",
      "20:00-21:00",
      "19:00-20:00",
      "18:00-19:00",
      "17:00-18:00"
    ],
    "submitMode": "api"
  },
  "submitModes": {
    "api": "接口直连（推荐）",
    "click": "页面点击"
  },
  "noticePatterns": {
    "success": [
      "预约成功",
      "预订成功",
      "下单成功",
      "提交成功",
      "订单提交成功"
    ],
    "failure": [
      "已被预定",
      "请重新选择时段",
      "预约失败",
      "下单失败",
      "提交失败",
      "无法预约",
      "已被预约",
      "库存不足",
      "请选择场地",
      "请先选择场地"
    ]
  },
  "api": {
    "rsaPublicKeyB64": "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAxmMSeXxh4BRwq8alvM1U4V9S/kO7+DBGRMxTEI7SW56prHjRCWVyW2gvFnXaayNwrlqkG8LgTbHKYOS1hA7F4aQ2KhGg/pdN8DGV4+KILJ4ATh4fKxr7XjOF4DW+Q3xhPGQEJ9ide+4bOjKRO8KfM8olJgz++YSnCjI+ncq0BBypGhC4cIMFeO6uQjDEI5VzTI0Y3iFWkQ3eVPFePl0PExeZQn6oDRr1nKvYo7dAdBwOjcbQsz2iuT45bU1mMBXiB8hkXBAa/Gs/HzH7P7sobihlVIjwMpr91qE4/2vTBRRDw/kMdgjArofTVAROIYIN1Aq6J+Mgw/zyL+Az/8aFdwIDAQAB",
    "sessionKeyAlphabet": "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "sessionKeyLength": 16,
    "endpoints": {
      "currentUser": "/system/user/currentUser",
      "venueInfo": "/manage/venue/queryVenueById",
      "dateList": "/manage/fieldDetail/queryFieldReserveSituationIsFull",
      "fieldSituation": "/manage/fieldDetail/queryFieldSituation",
      "confirmOrder": "/venue/personal/ConfirmOrder",
      "orderDetail": "/venue/personal/personalOrderDetail",
      "orderDetailRoute": "/pc/#/orderDetails/0",
      "returnUrlPath": "/#/paymentResult/1"
    },
    "tensionLabels": {
      "0": "正常",
      "1": "紧张",
      "2": "很紧张",
      "3": "非常紧张",
      "4": "很紧张(签退)"
    },
    "responseCodes": {
      "success": [
        0
      ],
      "captcha": [
        1002,
        1003
      ],
      "profile": [
        10001
      ],
      "serverError": [
        500
      ]
    },
    "rateLimitKeywords": {
      "daily": [
        "超过限制"
      ],
      "frequent": [
        "频繁"
      ]
    },
    "serverErrorKeywords": [
      "服务器错误"
    ],
    "consecutiveServerErrorLimit": 3,
    "consecutiveGridErrorLimit": 2,
    "requestTimeoutMs": 22000,
    "ipcTimeoutMs": 26000,
    "orderVerify": {
      "maxAttempts": 3,
      "retryDelayMs": 1000,
      "requestTimeoutMs": 6000,
      "confirmedStates": [
        "1",
        "16"
      ],
      "unpaidStates": [
        "0",
        "9"
      ],
      "cancelledStates": [
        "2",
        "8",
        "23"
      ]
    },
    "pollIntervalsMs": {
      "date": 400,
      "grid": 400,
      "frequentWait": 1000,
      "preReleaseCheckSeconds": 30
    }
  }
};
