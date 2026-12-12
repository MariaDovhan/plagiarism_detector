"""QSS stylesheet for the mint-green academic desktop theme."""

APP_STYLESHEET = """
QMainWindow, QWidget#RootContainer {
    background-color: #F1FFF9;
    color: #16241E;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 14px;
}

QFrame#CardFrame, QFrame#AuthCard, QFrame#ReportCard {
    background-color: #E3FCF2;
    border-radius: 20px;
    border: 1px solid #C6F1DE;
}

QFrame#WhitePanel {
    background-color: #FFFFFF;
    border-radius: 14px;
    border: 1px solid #D3ECE1;
}

QFrame#HistoryRow {
    background-color: #F7FFFC;
    border-radius: 18px;
    border: 1px solid #CBEAD9;
}

QFrame#HistoryRow:hover {
    background-color: #FFFFFF;
    border: 1px solid #3E8366;
}

QFrame#VerificationBanner {
    background-color: #FFF9E6;
    border: 1px solid #F0D27A;
    border-radius: 12px;
}

QFrame#WarningBanner {
    background-color: #FFF8E1;
    border: 1px solid #F5CE62;
    border-radius: 10px;
}

QLabel#TitleLabel {
    font-size: 28px;
    font-weight: 600;
    color: #16241E;
}

QLabel#SectionTitle {
    font-size: 18px;
    font-weight: 500;
    color: #16241E;
}

QLabel#ErrorLabel {
    color: #C62828;
    font-size: 13px;
    font-weight: 500;
}

QLabel#StageLabel {
    color: #1E4636;
    font-size: 15px;
    font-weight: 500;
}

QLabel#MutedLabel {
    color: #546E63;
    font-size: 13px;
}

QLineEdit {
    background-color: #FFFFFF;
    border: 1px solid #8DA69B;
    border-radius: 6px;
    padding: 8px 12px;
    font-size: 14px;
    color: #16241E;
}

QLineEdit:focus {
    border: 1.5px solid #3E8366;
}

QLineEdit[error="true"] {
    border: 1.5px solid #E53935;
}

QLineEdit#ReportTitleInput {
    background-color: #F8FFFC;
    border: 1px solid #CBEAD9;
    border-radius: 16px;
    padding: 7px 14px;
    font-size: 14px;
    color: #16241E;
}

QLineEdit#ReportTitleInput:focus {
    border: 1.5px solid #3E8366;
    background-color: #FFFFFF;
}

QPlainTextEdit#TextInputArea, QTextEdit#ReportTextArea {
    background-color: #FFFFFF;
    border: 1px solid #D3ECE1;
    border-radius: 6px;
    padding: 14px;
    font-size: 14px;
    line-height: 1.45;
    color: #16241E;
}

QPlainTextEdit#TextInputArea[error="true"] {
    border: 1.5px solid #E53935;
}

QPushButton#PrimaryButton {
    background-color: #3E8366;
    color: #FFFFFF;
    border: none;
    border-radius: 6px;
    padding: 9px 22px;
    font-size: 14px;
    font-weight: 600;
    min-height: 22px;
}

QPushButton#PrimaryButton:hover {
    background-color: #326C54;
}

QPushButton#PrimaryButton:disabled {
    background-color: #93B8A8;
    color: #F2F9F6;
}

QPushButton#SecondaryButton {
    background-color: #FFFFFF;
    color: #2E6B52;
    border: 1px solid #3E8366;
    border-radius: 6px;
    padding: 7px 16px;
    font-size: 13px;
    font-weight: 600;
}

QPushButton#SecondaryButton:hover {
    background-color: #EBF9F3;
}

QPushButton#NavLinkButton {
    background: transparent;
    border: none;
    color: #16241E;
    font-size: 15px;
    font-weight: 500;
    text-decoration: underline;
    padding: 4px 8px;
}

QPushButton#NavLinkButton:hover {
    color: #3E8366;
}

QPushButton#BackButton {
    background: transparent;
    border: none;
    color: #16241E;
    font-size: 20px;
    font-weight: 700;
    padding: 4px 10px;
}

QPushButton#BackButton:hover {
    color: #3E8366;
}

QPushButton#GhostRowButton {
    background: transparent;
    border: none;
    color: #546E63;
    font-size: 13px;
    font-weight: 600;
    padding: 4px 10px;
}

QPushButton#GhostRowButton:hover {
    color: #2E6B52;
    text-decoration: underline;
}

QProgressBar {
    border: none;
    background-color: #D7EFE4;
    border-radius: 4px;
    height: 8px;
    text-align: center;
}

QProgressBar::chunk {
    background-color: #3E8366;
    border-radius: 4px;
}

QCheckBox {
    spacing: 8px;
    color: #3A5248;
    font-size: 12px;
}

QCheckBox#RowSelectBox::indicator {
    width: 20px;
    height: 20px;
    border-radius: 11px;
    border: 1.5px solid #2A3F35;
    background-color: #FFFFFF;
}

QCheckBox#RowSelectBox::indicator:hover {
    border: 1.5px solid #3E8366;
}

QCheckBox#RowSelectBox::indicator:checked {
    background-color: #16241E;
    border: 3px solid #FFFFFF;
}
"""
