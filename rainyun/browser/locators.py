"""页面定位符（适配雨云改版后的登录页与赚取积分页）。"""

from selenium.webdriver.common.by import By

# 登录页（密码登录）
LOGIN_USER = (By.NAME, "login-field")
LOGIN_PASSWORD = (By.NAME, "login-password")
LOGIN_BTN = (
    By.XPATH,
    "//button[@type='submit' or (contains(normalize-space(.), '登') and contains(normalize-space(.), '录'))]",
)

# 人机验证弹窗（cap.rainyun.cn 点击式验证）
CAP_DIALOG = (By.CSS_SELECTOR, "div.cap-captcha-dialog")
CAP_WIDGET = (By.CSS_SELECTOR, "div.cap-captcha-dialog cap-widget")

# 每日签到任务入口：赚取积分页任务列表中的整行按钮
SIGN_IN_ENTRY = (By.XPATH, "//button[contains(@class, 'daily-check-in-task')]")
# 每日签到弹窗（“选择今日奖励”）
SIGN_IN_MODAL = (By.CSS_SELECTOR, "div.daily-check-in-modal .daily-check-in")
SIGN_IN_TITLE = (By.CSS_SELECTOR, "div.daily-check-in-modal .daily-check-in__title")
SIGN_IN_STATUS = (By.CSS_SELECTOR, "div.daily-check-in-modal .daily-check-in__status")
SIGN_IN_REWARDS = (By.CSS_SELECTOR, "div.daily-check-in-modal button.daily-check-in__reward")
# 奖励按钮内的文案节点（相对 CSS，需在奖励按钮元素上查找）
SIGN_IN_REWARD_AMOUNT = ".daily-check-in__amount"
