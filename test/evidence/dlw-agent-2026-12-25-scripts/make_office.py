import sys
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches
import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.enum.section import WD_ORIENT

folder = sys.argv[1]
p = Presentation()
slide = p.slides.add_slide(p.slide_layouts[5])
data = CategoryChartData(); data.categories = ['bar col', 'center']; data.add_series('solid auto', (1, 2))
chart = slide.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, Inches(1), Inches(1), Inches(5), Inches(3), data).chart
chart.has_legend = True; chart.legend.position = XL_LEGEND_POSITION.BOTTOM
slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(1), Inches(1)).text = 'bar center left'
slide.shapes.add_table(2, 2, 0, Inches(4), Inches(4), Inches(1))
p.save(folder + '/a.pptx')
d = docx.Document()
par = d.add_paragraph('bar center left auto'); par.alignment = WD_ALIGN_PARAGRAPH.CENTER
par.add_run().add_break(WD_BREAK.PAGE)
d.add_table(2, 2, style='Table Grid')
d.sections[0].orientation = WD_ORIENT.LANDSCAPE
d.save(folder + '/b.docx')
