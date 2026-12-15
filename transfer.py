# -*- coding: utf-8 -*-
"""TRANSFER - QGIS layer-to-layer feature transfer plugin."""

import os
import math
import traceback

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QAction, QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QProgressDialog, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from qgis.core import (
    QgsCoordinateTransform, QgsFeature, QgsProject,
    QgsVectorLayer, QgsWkbTypes,
)


class TransferDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.project = QgsProject.instance()
        self.setWindowTitle("TRANSFER - 图层数据迁移")
        self.setMinimumSize(820, 620)
        self.resize(940, 700)
        self._build_ui()
        self.refresh_layers()

    def _build_ui(self):
        root = QVBoxLayout(self)

        intro = QLabel(
            "选择源图层和目标图层，手动设置字段对应关系，然后执行要素迁移。"
            "\n字段顺序和字段类型名称不要求一致；FID/主键由目标数据源自行生成。"
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        layer_box = QGroupBox("1. 选择图层")
        layer_form = QFormLayout(layer_box)
        self.source_combo = QComboBox()
        self.target_combo = QComboBox()

        source_row = QHBoxLayout()
        source_row.addWidget(self.source_combo, 1)
        self.refresh_button = QPushButton("刷新图层")
        self.refresh_button.clicked.connect(self.refresh_layers)
        source_row.addWidget(self.refresh_button)

        layer_form.addRow("源图层 A：", source_row)
        layer_form.addRow("目标图层 B：", self.target_combo)
        root.addWidget(layer_box)

        mapping_box = QGroupBox("2. 手动设置字段对应关系")
        mapping_layout = QVBoxLayout(mapping_box)
        note = QLabel(
            "每一行表示一个源字段。右侧选择写入哪个目标字段；"
            "选择“-- 不迁移 --”即可跳过。相同名称字段会自动预匹配，你可以修改。"
        )
        note.setWordWrap(True)
        mapping_layout.addWidget(note)

        self.mapping_table = QTableWidget(0, 4)
        self.mapping_table.setHorizontalHeaderLabels(
            ["源字段 A", "源类型", "目标字段 B", "目标类型"]
        )
        self.mapping_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.mapping_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.mapping_table.verticalHeader().setVisible(False)
        header = self.mapping_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        mapping_layout.addWidget(self.mapping_table, 1)
        root.addWidget(mapping_box, 1)

        options_box = QGroupBox("3. 迁移选项")
        options_layout = QVBoxLayout(options_box)

        self.selected_only_check = QPushButton("迁移全部要素")
        self.selected_only_check.setCheckable(True)
        self.selected_only_check.setChecked(False)
        self.selected_only_check.setToolTip(
            "关闭：迁移源图层全部要素；开启：只迁移源图层当前选中的要素。"
        )
        self.selected_only_check.toggled.connect(self._update_selected_text)
        options_layout.addWidget(self.selected_only_check)

        self.geometry_check = QPushButton("复制几何")
        self.geometry_check.setCheckable(True)
        self.geometry_check.setChecked(True)
        self.geometry_check.setToolTip(
            "开启时复制源要素几何；如果两个图层坐标系不同，会自动转换到目标图层坐标系。"
        )
        options_layout.addWidget(self.geometry_check)
        root.addWidget(options_box)

        self.status_label = QLabel("等待选择图层。")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        buttons = QDialogButtonBox()
        self.run_button = buttons.addButton("开始迁移", QDialogButtonBox.AcceptRole)
        self.close_button = buttons.addButton(QDialogButtonBox.Close)
        self.run_button.clicked.connect(self.run_transfer)
        self.close_button.clicked.connect(self.reject)
        root.addWidget(buttons)

        self.source_combo.currentIndexChanged.connect(self.rebuild_mapping)
        self.target_combo.currentIndexChanged.connect(self.rebuild_mapping)

    def _update_selected_text(self, checked):
        self.selected_only_check.setText(
            "仅迁移选中要素" if checked else "迁移全部要素"
        )

    def _layer_display_name(self, layer):
        source = layer.source()
        if len(source) > 95:
            source = "…" + source[-92:]
        return "{}  [{}]".format(layer.name(), source)

    def refresh_layers(self):
        current_source = self.source_combo.currentData()
        current_target = self.target_combo.currentData()
        self.source_combo.blockSignals(True)
        self.target_combo.blockSignals(True)
        self.source_combo.clear()
        self.target_combo.clear()

        vector_layers = [
            layer for layer in self.project.mapLayers().values()
            if isinstance(layer, QgsVectorLayer) and layer.isValid()
        ]
        vector_layers.sort(key=lambda layer: layer.name().lower())

        for layer in vector_layers:
            label = self._layer_display_name(layer)
            self.source_combo.addItem(label, layer.id())
            self.target_combo.addItem(label, layer.id())

        if current_source:
            idx = self.source_combo.findData(current_source)
            if idx >= 0:
                self.source_combo.setCurrentIndex(idx)
        if current_target:
            idx = self.target_combo.findData(current_target)
            if idx >= 0:
                self.target_combo.setCurrentIndex(idx)

        self.source_combo.blockSignals(False)
        self.target_combo.blockSignals(False)
        self.rebuild_mapping()
        self.status_label.setText(
            "已加载 {} 个有效矢量图层。源图层和目标图层可以来自不同的 GPKG 文件。".format(
                len(vector_layers)
            )
        )

    def _selected_layer(self, combo):
        layer_id = combo.currentData()
        return self.project.mapLayer(layer_id) if layer_id else None

    def rebuild_mapping(self):
        source = self._selected_layer(self.source_combo)
        target = self._selected_layer(self.target_combo)
        self.mapping_table.setRowCount(0)
        if not source or not target:
            return

        target_fields = []
        primary_indexes = set(target.primaryKeyAttributes())
        for index, field in enumerate(target.fields()):
            if index not in primary_indexes and field.name().lower() != "fid":
                target_fields.append(field)

        source_primary_indexes = set(source.primaryKeyAttributes())
        for source_index, source_field in enumerate(source.fields()):
            if source_index in source_primary_indexes or source_field.name().lower() == "fid":
                continue

            row = self.mapping_table.rowCount()
            self.mapping_table.insertRow(row)
            source_item = QTableWidgetItem(source_field.name())
            source_item.setData(Qt.UserRole, source_field.name())
            self.mapping_table.setItem(row, 0, source_item)
            self.mapping_table.setItem(
                row, 1, QTableWidgetItem(source_field.typeName())
            )

            combo = QComboBox()
            combo.addItem("-- 不迁移 --", None)
            for target_field in target_fields:
                combo.addItem(
                    "{} ({})".format(target_field.name(), target_field.typeName()),
                    target_field.name(),
                )

            match_index = -1
            source_name = source_field.name().casefold()
            for i in range(1, combo.count()):
                target_name = combo.itemData(i)
                if target_name and target_name.casefold() == source_name:
                    match_index = i
                    break
            if match_index >= 0:
                combo.setCurrentIndex(match_index)

            self.mapping_table.setCellWidget(row, 2, combo)
            self.mapping_table.setItem(row, 3, QTableWidgetItem(""))
            combo.currentIndexChanged.connect(
                lambda _index, r=row: self._update_target_type(r)
            )
            self._update_target_type(row)

        self.status_label.setText(
            "源：{} 个要素；目标：{} 个要素。请检查字段映射。".format(
                source.featureCount(), target.featureCount()
            )
        )

    def _update_target_type(self, row):
        combo = self.mapping_table.cellWidget(row, 2)
        if not combo:
            return
        target_name = combo.currentData()
        target = self._selected_layer(self.target_combo)
        label = ""
        if target and target_name:
            index = target.fields().indexFromName(target_name)
            if index >= 0:
                label = target.fields().at(index).typeName()
        item = self.mapping_table.item(row, 3)
        if item:
            item.setText(label)

    def _get_mapping(self):
        mapping = []
        used_targets = {}
        for row in range(self.mapping_table.rowCount()):
            source_item = self.mapping_table.item(row, 0)
            target_combo = self.mapping_table.cellWidget(row, 2)
            if not source_item or not target_combo:
                continue
            source_name = source_item.data(Qt.UserRole)
            target_name = target_combo.currentData()
            if not target_name:
                continue
            if target_name in used_targets:
                raise ValueError(
                    "目标字段“{}”被重复映射：源字段“{}”和“{}”。".format(
                        target_name, used_targets[target_name], source_name
                    )
                )
            used_targets[target_name] = source_name
            mapping.append((source_name, target_name))
        if not mapping:
            raise ValueError("至少需要设置一组字段对应关系。")
        return mapping

    @staticmethod
    def _is_null(value):
        if value is None:
            return True
        try:
            return not value.isValid() or value.isNull()
        except Exception:
            return False

    @classmethod
    def _convert_value(cls, value, target_field):
        if cls._is_null(value):
            return None

        type_name = (target_field.typeName() or "").lower().replace(" ", "")
        if any(token in type_name for token in (
            "varchar", "character", "text", "string", "char"
        )):
            return str(value)

        if any(token in type_name for token in (
            "integer", "int", "smallint", "bigint"
        )):
            number = float(value)
            if not math.isfinite(number) or not number.is_integer():
                raise ValueError("值 {!r} 不能无损转换为整数".format(value))
            return int(number)

        if any(token in type_name for token in (
            "real", "double", "float", "numeric", "decimal"
        )):
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("值 {!r} 不是有效数字".format(value))
            return number

        if "bool" in type_name:
            if isinstance(value, str):
                lowered = value.strip().lower()
                if lowered in ("1", "true", "yes", "是"):
                    return True
                if lowered in ("0", "false", "no", "否"):
                    return False
                raise ValueError("无法转换为布尔值：{!r}".format(value))
            return bool(value)

        return value

    def run_transfer(self):
        source = self._selected_layer(self.source_combo)
        target = self._selected_layer(self.target_combo)

        if not source or not target:
            QMessageBox.warning(self, "TRANSFER", "请选择源图层和目标图层。")
            return
        if source.id() == target.id():
            QMessageBox.warning(self, "TRANSFER", "源图层和目标图层不能是同一个图层。")
            return
        if target.isEditable():
            QMessageBox.warning(
                self, "TRANSFER",
                "目标图层当前处于编辑状态。请先保存或退出编辑，再执行迁移。",
            )
            return
        if target.dataProvider().isReadOnly():
            QMessageBox.critical(
                self, "TRANSFER",
                "目标图层为只读状态，无法写入。请检查文件权限或数据源锁定情况。",
            )
            return

        try:
            mapping = self._get_mapping()
        except Exception as error:
            QMessageBox.warning(self, "字段映射有误", str(error))
            return

        if self.selected_only_check.isChecked():
            features = source.selectedFeatures()
            if not features:
                QMessageBox.warning(
                    self, "TRANSFER",
                    "你选择了“仅迁移选中要素”，但源图层当前没有选中任何要素。",
                )
                return
        else:
            features = list(source.getFeatures())

        if not features:
            QMessageBox.information(self, "TRANSFER", "源图层没有可迁移的要素。")
            return

        copy_geometry = self.geometry_check.isChecked()
        source_has_geometry = source.wkbType() != QgsWkbTypes.NoGeometry
        target_has_geometry = target.wkbType() != QgsWkbTypes.NoGeometry

        if copy_geometry and source_has_geometry and not target_has_geometry:
            answer = QMessageBox.question(
                self, "几何提示",
                "源图层有几何，但目标图层是无几何表。本次将只迁移属性，不复制几何。是否继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            copy_geometry = False

        if (
            copy_geometry and source_has_geometry and target_has_geometry
            and QgsWkbTypes.geometryType(source.wkbType())
            != QgsWkbTypes.geometryType(target.wkbType())
        ):
            QMessageBox.warning(
                self, "几何类型不匹配",
                "源图层与目标图层的几何类型不同。为避免写入错误，本次迁移已停止。"
                "请先统一目标图层几何类型，或取消“复制几何”后仅迁移属性。",
            )
            return

        summary = (
            "源图层：{}\n目标图层：{}\n待迁移要素：{}\n字段映射：{} 组\n"
            "复制几何：{}\n\n本操作采用追加模式，不会删除目标图层已有要素。\n确认开始迁移吗？"
        ).format(
            source.name(), target.name(), len(features), len(mapping),
            "是" if copy_geometry else "否",
        )
        if QMessageBox.question(
            self, "确认迁移", summary,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return

        transform = None
        if (
            copy_geometry and source_has_geometry and target_has_geometry
            and source.crs() != target.crs()
        ):
            transform = QgsCoordinateTransform(
                source.crs(), target.crs(), self.project
            )

        target_fields = target.fields()
        target_indexes = {
            target_name: target_fields.indexFromName(target_name)
            for _, target_name in mapping
        }
        target_field_objects = {
            target_name: target_fields.at(target_indexes[target_name])
            for _, target_name in mapping
        }

        progress = QProgressDialog(
            "正在迁移要素……", "取消", 0, len(features), self
        )
        progress.setWindowTitle("TRANSFER")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)

        if not target.startEditing():
            progress.close()
            QMessageBox.critical(
                self, "TRANSFER",
                "目标图层无法进入编辑状态。请检查 GPKG 是否只读、是否被其他程序占用，以及文件夹写入权限。",
            )
            return

        success = 0
        failed = 0
        conversion_errors = []
        add_errors = []
        cancelled = False

        try:
            for position, old_feature in enumerate(features, start=1):
                if progress.wasCanceled():
                    cancelled = True
                    break

                new_feature = QgsFeature(target_fields)
                if copy_geometry and source_has_geometry and target_has_geometry:
                    geometry = old_feature.geometry()
                    if geometry and not geometry.isNull():
                        geometry = geometry.clone()
                        if transform:
                            geometry.transform(geometry and transform)
                        new_feature.setGeometry(geometry)

                for source_name, target_name in mapping:
                    value = old_feature[source_name]
                    target_field = target_field_objects[target_name]
                    try:
                        converted = self._convert_value(value, target_field)
                    except Exception as error:
                        conversion_errors.append(
                            "源要素 FID {}，字段 {} -> {}，原值 {!r}：{}".format(
                                old_feature.id(), source_name, target_name, value, error
                            )
                        )
                        converted = None
                    new_feature.setAttribute(target_indexes[target_name], converted)

                if target.addFeature(new_feature):
                    success += 1
                else:
                    failed += 1
                    if len(add_errors) < 30:
                        add_errors.append(
                            "源要素 FID {}：{}".format(
                                old_feature.id(), target.dataProvider().errors()
                            )
                        )
                progress.setValue(position)

            progress.setValue(len(features))

            if cancelled:
                target.rollBack()
                QMessageBox.information(
                    self, "已取消",
                    "用户取消了迁移。本次尚未提交的数据已全部回滚。",
                )
                return

            if not target.commitChanges():
                errors = target.commitErrors()
                target.rollBack()
                QMessageBox.critical(
                    self, "保存失败",
                    "目标图层提交失败，已回滚本次迁移。\n\n{}".format("\n".join(errors)),
                )
                return

            target.updateExtents()
            target.triggerRepaint()

            result = [
                "迁移完成。", "",
                "源图层：{}".format(source.name()),
                "目标图层：{}".format(target.name()),
                "待迁移：{}".format(len(features)),
                "成功添加：{}".format(success),
                "添加失败：{}".format(failed),
                "字段内容转换异常：{}".format(len(conversion_errors)),
                "目标图层当前要素总数：{}".format(target.featureCount()),
            ]
            if conversion_errors:
                result.extend([
                    "", "字段转换异常（最多显示前 20 条；异常值已置为 NULL）：",
                    *conversion_errors[:20],
                ])
            if add_errors:
                result.extend([
                    "", "添加失败详情（最多显示前 10 条）：",
                    *add_errors[:10],
                ])

            QMessageBox.information(
                self, "TRANSFER - 迁移结果", "\n".join(result)
            )
            self.status_label.setText(
                "完成：成功 {}，失败 {}，字段转换异常 {}。".format(
                    success, failed, len(conversion_errors)
                )
            )

        except Exception:
            target.rollBack()
            QMessageBox.critical(
                self, "TRANSFER 发生错误", traceback.format_exc()
            )
        finally:
            progress.close()


class TransferPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.dialog = None

    def initGui(self):
        icon_path = os.path.join(os.path.dirname(__file__), "icon.svg")
        self.action = QAction(
            QIcon(icon_path), "TRANSFER - 图层数据迁移",
            self.iface.mainWindow(),
        )
        self.action.setToolTip("手动匹配字段，将要素从一个图层迁移到另一个图层")
        self.action.triggered.connect(self.run)
        self.iface.addPluginToMenu("&TRANSFER", self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        if self.action:
            self.iface.removePluginMenu("&TRANSFER", self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None

    def run(self):
        self.dialog = TransferDialog(self.iface, self.iface.mainWindow())
        self.dialog.exec()
