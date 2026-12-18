import java.io.PrintStream;
import java.util.*;

// Training harness for the javac AppCDS archive built in ../Dockerfile. It has
// the shape of a generated test harness: one static method per test, each
// catching Throwable, results written as JSON to a stream captured early.
public class Main {
    private static final PrintStream OUT = System.out;
    private static final StringBuilder RESULTS = new StringBuilder();
    private static int index = 0;

    private static String esc(String s) {
        StringBuilder sb = new StringBuilder();
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                default:
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
            }
        }
        return sb.toString();
    }

    private static void record(String actual, String error) {
        if (index > 0) {
            RESULTS.append(',');
        }
        RESULTS.append("{\"test\":").append(index++)
            .append(",\"actual\":\"").append(esc(actual))
            .append("\",\"error\":\"").append(esc(error)).append("\"}");
    }

    static void test0() {
        try {
            int r = Solution.countVowels("hello");
            record(String.valueOf(r), "");
        } catch (Throwable t) {
            record("", t.toString());
        }
    }

    static void test1() {
        try {
            double r = Solution.average(new int[] {1, 2, 3, 4});
            record(Double.toString(r), "");
        } catch (Throwable t) {
            record("", t.toString());
        }
    }

    static void test2() {
        try {
            boolean r = Solution.isPalindrome("racecar");
            record(Boolean.toString(r), "");
        } catch (Throwable t) {
            record("", t.toString());
        }
    }

    static void test3() {
        try {
            List<Integer> r = Solution.evens(Arrays.asList(1, 2, 3, 4, 5, 6));
            record(r.toString(), "");
        } catch (Throwable t) {
            record("", t.toString());
        }
    }

    static void test4() {
        try {
            String[] r = Solution.sortedWords("the quick brown fox");
            record(Arrays.toString(r), "");
        } catch (Throwable t) {
            record("", t.toString());
        }
    }

    static void test5() {
        try {
            Map<Character, Integer> r = Solution.letterCounts("banana");
            record(new TreeMap<>(r).toString(), "");
        } catch (Throwable t) {
            record("", t.toString());
        }
    }

    public static void main(String[] args) {
        Runtime.getRuntime().addShutdownHook(new Thread(() -> OUT.flush()));
        test0();
        test1();
        test2();
        test3();
        test4();
        test5();
        OUT.println("[" + RESULTS + "]");
    }
}
